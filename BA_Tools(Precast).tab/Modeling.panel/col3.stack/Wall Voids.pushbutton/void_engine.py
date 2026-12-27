from pyrevit import DB
from System import Guid, String
from System.Collections.Generic import List

SOURCE_FAMILY = 'NC-M-Wall Cut-out1'
SOURCE_FAMILIES = ('NC-M-Wall Cut-out1', 'NC-M-Wall Cut-out', 'NC-M-Wall Cut-out-1', 'NC-M-Wall Cut-out2')
TARGET_FAMILY = 'NCP-STR-MEP Cutout_V1'
SCHEMA_ID = Guid('983d7d11-cfe4-4558-bd1c-e187ad3d8b67')
TOL = 2.0 / 304.8
SEARCH = 25.0 / 304.8


class NoMaterialCut(ValueError):
    pass


def host_walls(doc, elements):
    walls = {}
    for element in elements:
        members = ([doc.GetElement(i) for i in element.GetMemberIds()]
                   if isinstance(element, DB.AssemblyInstance) else [element])
        for member in members:
            if isinstance(member, DB.Wall):
                walls[number(member)] = member
    return [walls[key] for key in sorted(walls)]


def clip_small_wall_edge_overlap(item):
    wall = item['wall']
    axis = wall.Location.Curve if isinstance(wall.Location, DB.LocationCurve) else None
    if not isinstance(axis, DB.Line) or abs(axis.Direction.DotProduct(item['x'])) < 0.999:
        return None
    bb = wall.get_BoundingBox(None)
    if bb is None:
        return None
    points = [DB.XYZ(x,y,z) for x in (bb.Min.X,bb.Max.X)
              for y in (bb.Min.Y,bb.Max.Y) for z in (bb.Min.Z,bb.Max.Z)]
    limits = [p.DotProduct(item['x']) for p in points]
    center = item['point'].DotProduct(item['x'])
    left, right = center-item['length']/2, center+item['length']/2
    clipped_left, clipped_right = max(left,min(limits)), min(right,max(limits))
    trim = item['length']-(clipped_right-clipped_left)
    if trim <= 1e-8 or trim > TOL or clipped_right-clipped_left <= TOL:
        return None
    clipped = dict(item)
    clipped['length'] = clipped_right-clipped_left
    clipped['point'] = item['point']+item['x'].Multiply((clipped_left+clipped_right)/2-center)
    clipped['face_point'] = clipped['point']
    clipped['edge_trim_mm'] = trim*304.8
    return clipped


def number(element):
    return element.Id.Value


def dimension(element, name):
    ps = list(element.GetParameters(name))
    if len(ps) != 1 or ps[0].StorageType != DB.StorageType.Double:
        raise ValueError('Missing or ambiguous length parameter: ' + name)
    p = ps[0]
    if not DB.UnitUtils.IsValidUnit(p.Definition.GetDataType(), DB.UnitTypeId.Feet):
        raise ValueError('Parameter is not a length: ' + name)
    value = p.AsDouble()
    if value <= 0:
        raise ValueError('Dimension must be positive: ' + name)
    return value


def write_dimension(element, name, value):
    ps = list(element.GetParameters(name))
    if len(ps) != 1 or ps[0].IsReadOnly:
        raise ValueError('Target parameter is missing, ambiguous or read-only: ' + name)
    if ps[0].Definition.GetDataType() != DB.SpecTypeId.Length:
        raise ValueError('Target parameter is not a length: ' + name)
    ps[0].Set(value)
    element.Document.Regenerate()
    if abs(ps[0].AsDouble() - value) > 1e-8:
        raise ValueError('Failed to set exact dimension: ' + name)


def schema(create=False):
    s = DB.ExtensibleStorage.Schema.Lookup(SCHEMA_ID)
    if s is None and create:
        b = DB.ExtensibleStorage.SchemaBuilder(SCHEMA_ID)
        b.SetSchemaName('NCPLinkedWallVoidV1')
        b.SetReadAccessLevel(DB.ExtensibleStorage.AccessLevel.Public)
        b.SetWriteAccessLevel(DB.ExtensibleStorage.AccessLevel.Public)
        b.AddSimpleField('SourceKey', String)
        b.AddSimpleField('Fingerprint', String)
        s = b.Finish()
    return s


def tag_value(instance, field):
    s = schema()
    if s is None:
        return None
    ent = instance.GetEntity(s)
    return ent.Get[String](s.GetField(field)) if ent.IsValid() else None


def tag(instance, key, fingerprint):
    s = schema(True)
    ent = DB.ExtensibleStorage.Entity(s)
    ent.Set[String](s.GetField('SourceKey'), key)
    ent.Set[String](s.GetField('Fingerprint'), fingerprint)
    instance.SetEntity(ent)


def floor_sources(link, level_id):
    ld = link.GetLinkDocument()
    return [e for e in DB.FilteredElementCollector(ld).OfClass(DB.FamilyInstance)
            if e.Symbol.Family.Name == SOURCE_FAMILY and e.LevelId == level_id]


def uv(face, point):
    d = point - face.Origin
    return DB.UV(d.DotProduct(face.XVector), d.DotProduct(face.YVector))


def face_bounds_contain(face, points):
    bb = face.GetBoundingBox()
    for p in points:
        q = uv(face, p)
        if q.U < bb.Min.U - TOL or q.U > bb.Max.U + TOL or q.V < bb.Min.V - TOL or q.V > bb.Max.V + TOL:
            return False
    return True


def geometry_origin(source, length, height):
    inverse = source.GetTransform().Inverse
    candidates = []
    def walk(objects, transform):
        for obj in objects:
            if isinstance(obj, DB.GeometryInstance):
                walk(obj.GetSymbolGeometry(), transform.Multiply(obj.Transform))
            elif isinstance(obj, DB.Solid) and obj.Volume > 1e-10:
                bb = obj.GetBoundingBox()
                bt = transform.Multiply(bb.Transform)
                points = [bt.OfPoint(DB.XYZ(x,y,z)) for x in [bb.Min.X,bb.Max.X] for y in [bb.Min.Y,bb.Max.Y] for z in [bb.Min.Z,bb.Max.Z]]
                xmin,xmax = min(p.X for p in points),max(p.X for p in points)
                zmin,zmax = min(p.Z for p in points),max(p.Z for p in points)
                score = abs(xmax-xmin-length)+abs(zmax-zmin-height)
                candidates.append((score,(xmin+xmax)/2,(zmin+zmax)/2))
    walk(source.get_Geometry(DB.Options()),inverse)
    if not candidates:
        raise ValueError('Source model geometry is unavailable; cannot verify placement origin')
    candidates.sort(key=lambda row:row[0])
    score,x,z = candidates[0]
    if score > 1.0/304.8:
        raise ValueError('Source solid footprint does not match LENGTH/HEIGHT; placement requires review')
    return DB.XYZ(x,0,z)


def source_data(link, source):
    if not isinstance(source.Location, DB.LocationPoint):
        raise ValueError('Source has no point location')
    tr = link.GetTotalTransform().Multiply(source.GetTransform())
    if abs(tr.BasisZ.DotProduct(DB.XYZ.BasisZ)) < 0.999 or abs(tr.BasisX.Z) > 0.001:
        raise ValueError('Tilted source is unsupported')
    length, height, depth = [dimension(source, n) for n in ['LENGTH', 'HEIGHT', 'DEPTH']]
    center = tr.OfPoint(geometry_origin(source, length, height))
    x = tr.BasisX.Normalize()
    z = DB.XYZ.BasisZ
    corners = [center + x.Multiply(a * length / 2) + z.Multiply(b * height / 2)
               for a in [-1, 1] for b in [-1, 1]]
    key = link.UniqueId + '|' + source.UniqueId
    fingerprint = '|'.join('{:.9f}'.format(v) for v in
                           [center.X, center.Y, center.Z, x.X, x.Y, tr.BasisY.X, tr.BasisY.Y, length, height, depth])
    return {'source': source, 'center': center, 'x': x, 'normal': tr.BasisY.Normalize(),
            'length': length, 'height': height, 'depth': depth, 'corners': corners,
            'key': key, 'fingerprint': fingerprint}


def overlaps_existing(item, wall, point, existing):
    x = item['x']
    normal = item.get('host_normal', item['normal'])
    wanted_mid = point-normal.Multiply(item['depth']/2)
    for inst in existing:
        if not inst.Host or inst.Host.Id != wall.Id:
            continue
        try:
            tr = inst.GetTransform()
            if abs(tr.BasisZ.DotProduct(normal)) < 0.999 or abs(tr.BasisX.DotProduct(x)) < 0.999:
                continue
            length = dimension(inst,'Length')
            height = dimension(inst,'Height')
            width = dimension(inst,'Width') if inst.LookupParameter('Width') else dimension(inst.Symbol,'Width')
            mid = tr.Origin+tr.BasisX.Multiply(length/2)+tr.BasisY.Multiply(height/2)-tr.BasisZ.Multiply(width/2)
            delta = mid-wanted_mid
            if abs(delta.DotProduct(normal))+item['depth']/2 <= width/2+TOL and abs(delta.DotProduct(x))+item['length']/2 <= length/2+TOL and abs(delta.Z)+item['height']/2 <= height/2+TOL:
                return number(inst)
        except Exception:
            continue
    return None


def plan(doc, link, walls):
    walls = list(walls)
    if not walls or any(not isinstance(w, DB.Wall) for w in walls):
        raise ValueError('Select host walls before running this button')
    selected = set(number(w) for w in walls)
    for aid in set(w.AssemblyInstanceId for w in walls if w.AssemblyInstanceId != DB.ElementId.InvalidElementId):
        walls.extend(w for w in host_walls(doc, [doc.GetElement(aid)]) if number(w) not in selected)
    existing = [e for e in DB.FilteredElementCollector(doc).OfClass(DB.FamilyInstance)
                if e.Symbol.Family.Name in [TARGET_FAMILY, 'NCP-Void(Instance)', 'NCP-Void']]
    tracked = {}
    for e in existing:
        key = tag_value(e, 'SourceKey')
        if key:
            tracked.setdefault(key, []).append(e)
    faces = {}
    for wall in walls:
        if wall.WallType.Kind != DB.WallKind.Basic:
            continue
        rows = []
        for side in [DB.ShellLayerType.Interior, DB.ShellLayerType.Exterior]:
            try:
                refs = DB.HostObjectUtils.GetSideFaces(wall, side)
            except Exception:
                continue
            for ref in refs:
                face = wall.GetGeometryObjectFromReference(ref)
                if isinstance(face, DB.PlanarFace) and abs(face.FaceNormal.Z) < 0.001:
                    rows.append((ref, face))
        faces[wall.Id.Value] = rows
    ready, skipped = [], []
    covered_groups, selected_groups = set(), set()
    sources = [e for e in DB.FilteredElementCollector(link.GetLinkDocument()).OfClass(DB.FamilyInstance)
               if e.Symbol.Family.Name in SOURCE_FAMILIES]
    label = link.GetLinkDocument().Title
    for source in sources:
        try:
            original = source_data(link, source)
            volume_points = original['corners']+[p-original['normal'].Multiply(original['depth']) for p in original['corners']]
            lo = DB.XYZ(min(p.X for p in volume_points), min(p.Y for p in volume_points), min(p.Z for p in volume_points))
            hi = DB.XYZ(max(p.X for p in volume_points), max(p.Y for p in volume_points), max(p.Z for p in volume_points))
            for wall in walls:
                bb = wall.get_BoundingBox(None)
                if not bb or lo.X > bb.Max.X+TOL or hi.X < bb.Min.X-TOL or lo.Y > bb.Max.Y+TOL or hi.Y < bb.Min.Y-TOL or lo.Z > bb.Max.Z+TOL or hi.Z < bb.Min.Z-TOL:
                    continue
                item = dict(original)
                item['key'] = original['key']+'|'+wall.UniqueId
                item['link_name'] = label
                item['link_id'] = link.Id.Value
                old = [e for key in [item['key'], original['key']] for e in tracked.get(key,[]) if e.Host and e.Host.Id == wall.Id]
                if old:
                    same = tag_value(old[0],'Fingerprint') == item['fingerprint']
                    item['wall'] = wall
                    if same and wall.AssemblyInstanceId != DB.ElementId.InvalidElementId:
                        covered_groups.add(group_key(item))
                        if number(wall) in selected:
                            selected_groups.add(group_key(item))
                    if (same and len(old) == 1 and old[0].Symbol.Family.Name == TARGET_FAMILY
                            and wall.AssemblyInstanceId != DB.ElementId.InvalidElementId
                            and old[0].AssemblyInstanceId == DB.ElementId.InvalidElementId):
                        item.update(wall=wall, existing=old[0])
                        ready.append(item)
                        continue
                    reason = 'Already created: {}'.format(number(old[0])) if same else 'Source changed; review existing void {} manually'.format(number(old[0]))
                    skipped.append((number(source),label+'; wall {}: '.format(number(wall))+reason))
                    continue
                matches = []
                for ref, face in faces.get(wall.Id.Value,[]):
                    dot = face.FaceNormal.DotProduct(item['normal'])
                    if abs(dot) < 0.95:
                        continue
                    front = item['center'] if dot > 0 else item['center']-item['normal'].Multiply(item['depth'])
                    distance = (front-face.Origin).DotProduct(face.FaceNormal)
                    projected = front-face.FaceNormal.Multiply(distance)
                    corners = [projected+item['x'].Multiply(a*item['length']/2)+DB.XYZ.BasisZ.Multiply(b*item['height']/2) for a in [-1,1] for b in [-1,1]]
                    uvs = [uv(face,p) for p in corners]
                    fb = face.GetBoundingBox()
                    if min(p.U for p in uvs)>fb.Max.U+TOL or max(p.U for p in uvs)<fb.Min.U-TOL or min(p.V for p in uvs)>fb.Max.V+TOL or max(p.V for p in uvs)<fb.Min.V-TOL:
                        continue
                    reaches = distance >= -TOL and distance < item['depth']-TOL
                    matches.append((0 if reaches else 1,abs(distance),0 if dot>0 else 1,ref,face,projected,front,uvs))
                if not matches:
                    skipped.append((number(source),label+'; wall {}: no parallel hosting face intersects the opening footprint'.format(number(wall))))
                    continue
                matches.sort(key=lambda m:(m[0],m[1],m[2]))
                _,distance,_,ref,face,projected,front,uvs = matches[0]
                if wall.AssemblyInstanceId != DB.ElementId.InvalidElementId:
                    bounds = face.GetBoundingBox()
                    if any(min(max(getattr(p,k) for p in uvs),getattr(bounds.Max,k)) -
                           max(min(getattr(p,k) for p in uvs),getattr(bounds.Min,k)) <= 1e-7
                           for k in ('U','V')):
                        continue
                    axis = wall.Location.Curve if isinstance(wall.Location, DB.LocationCurve) else None
                    if isinstance(axis, DB.Line) and abs(axis.Direction.DotProduct(item['x'])) > 0.999999:
                        limits = [face.Evaluate(DB.UV(u,v)).DotProduct(item['x'])
                                  for u in (bounds.Min.U,bounds.Max.U) for v in (bounds.Min.V,bounds.Max.V)]
                        item['limits'] = (min(limits),max(limits))
                item.update({'wall':wall,'reference':ref,'point':projected,'face_point':projected,'linked_plane_offset_mm':distance*304.8,'host_normal':face.FaceNormal})
                covered = overlaps_existing(item,wall,projected,existing)
                if covered:
                    skipped.append((number(source),label+'; wall {}: fully covered by existing void {}'.format(number(wall),covered)))
                    continue
                ready.append(item)
        except Exception as ex:
            skipped.append((number(source),label+': '+str(ex)))
    chosen = selected_groups.union(group_key(i) for i in ready if number(i['wall']) in selected)
    ready = [i for i in ready if group_key(i) in chosen]
    for item in ready:
        if 'limits' not in item:
            continue
        if group_key(item) not in covered_groups and not any(group_key(other) == group_key(item) and other is not item for other in ready):
            continue
        lo, hi = item['limits']
        center = item['point'].DotProduct(item['x'])
        left = max(lo, center-item['length']/2)
        right = min(hi, center+item['length']/2)
        if right > left and right-left < item['length']-1e-7:
            item['point'] = item['point'] + item['x'].Multiply((left+right)/2-center)
            item['length'] = right-left
    return ready, skipped


def group_key(item):
    aid = item['wall'].AssemblyInstanceId
    return item['key'] if aid == DB.ElementId.InvalidElementId else (aid.Value, item['key'].rsplit('|', 1)[0])


def erection_faces(doc, ready, protected=None):
    walls = set(number(i['wall']) for i in ready)
    siblings = {}
    for aid in set(i['wall'].AssemblyInstanceId for i in ready if i['wall'].AssemblyInstanceId != DB.ElementId.InvalidElementId):
        members = host_walls(doc, [doc.GetElement(aid)])
        for w in members:
            siblings[number(w)] = members
            walls.add(number(w))
    normals = {}
    for symbol in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol):
        if symbol.Family.Name != 'NCP-Erection Mark':
            continue
        for mark in DB.FilteredElementCollector(doc).WherePasses(DB.FamilyInstanceFilter(doc, symbol.Id)):
            host = mark.Host
            if not host or number(host) not in walls:
                continue
            ref = mark.HostFace
            if ref and ref.ElementId == host.Id:
                if protected is not None:
                    protected.setdefault(number(host), []).append(
                        (mark, ref.ConvertToStableRepresentation(doc), mark.GetTransform()))
                face = host.GetGeometryObjectFromReference(ref)
                if isinstance(face, DB.PlanarFace):
                    normals.setdefault(number(host), []).append(face.FaceNormal)
    direct = dict(normals)
    for key, members in siblings.items():
        if key not in direct:
            normals[key] = [n for w in members for n in direct.get(number(w), [])]
    return normals


def opening_face(item, normals):
    wall = item['wall']
    if item['depth'] >= wall.Width - 1e-8:
        return 'Full Opening'
    dots = [item['host_normal'].DotProduct(n) for n in normals.get(number(wall), [])]
    if dots and min(dots) > 0.999:
        return 'MF'
    if dots and max(dots) < -0.999:
        return 'BE'
    raise ValueError('Partial cut skipped: check missing, conflicting or misaligned NCP-Erection Mark on this wall')


def set_opening_face(inst, label):
    for name, flag in [('Mold Face', 'MF'), ('Back Elevation', 'BE')]:
        params = list(inst.GetParameters(name))
        if len(params) != 1 or params[0].IsReadOnly or params[0].StorageType != DB.StorageType.Integer:
            raise ValueError('Check writable instance parameter: ' + name)
        params[0].Set(int(label == flag))
    inst.Document.Regenerate()
    if (inst.LookupParameter('Opening Face').AsString() != label or
            inst.LookupParameter('Mold Face').AsInteger() != int(label == 'MF') or
            inst.LookupParameter('Back Elevation').AsInteger() != int(label == 'BE')):
        raise ValueError('Opening Face verification failed: ' + label)


def check_marks(doc, marks):
    for mark, face_id, original in marks:
        if (not mark.IsValidObject or not mark.HostFace or
                mark.HostFace.ConvertToStableRepresentation(doc) != face_id or
                not mark.GetTransform().AlmostEqual(original)):
            raise ValueError('Cut would detach or move an erection mark; opening rolled back')


def create_one(doc, base, item, schedule_level=None):
    wall = item['wall']
    volume = wall.get_Parameter(DB.BuiltInParameter.HOST_VOLUME_COMPUTED)
    if volume is None:
        raise ValueError('Wall volume cannot be verified')
    before = volume.AsDouble()
    symbol = base
    if not symbol.IsActive:
        symbol.Activate()
        doc.Regenerate()
    x = item['x']
    y = item['host_normal'].CrossProduct(x).Normalize()
    corner = item['point'] - x.Multiply(item['length'] / 2) - y.Multiply(item['height'] / 2)
    inst = doc.Create.NewFamilyInstance(item['reference'], corner, x, symbol)
    write_dimension(inst, 'Length', item['length'])
    write_dimension(inst, 'Height', item['height'])
    write_dimension(inst, 'Width', item['depth'])
    doc.Regenerate()
    if schedule_level is None:
        schedule_level = doc.GetElement(wall.LevelId)
    if schedule_level:
        p = inst.get_Parameter(DB.BuiltInParameter.INSTANCE_SCHEDULE_ONLY_LEVEL_PARAM)
        if p and not p.IsReadOnly:
            p.Set(schedule_level.Id)
    doc.Regenerate()
    if volume.AsDouble() >= before - 1e-8:
        if DB.InstanceVoidCutUtils.IsVoidInstanceCuttingElement(inst) and DB.InstanceVoidCutUtils.CanBeCutWithVoid(wall):
            if not DB.InstanceVoidCutUtils.InstanceVoidCutExists(wall, inst):
                DB.InstanceVoidCutUtils.AddInstanceVoidCut(doc, wall, inst)
                doc.Regenerate()
    set_opening_face(inst, item['opening_face'])
    removed = before - volume.AsDouble()
    if removed <= 1e-8:
        raise NoMaterialCut('No wall material was cut; creation rolled back')
    tr = inst.GetTransform()
    actual_center = tr.Origin + tr.BasisX.Multiply(item['length'] / 2) + tr.BasisY.Multiply(item['height'] / 2)
    if actual_center.DistanceTo(item['point']) > 1e-6:
        raise ValueError('Placement centre verification failed')
    for name, expected in [('Length', item['length']), ('Height', item['height'])]:
        if abs(dimension(inst, name) - expected) > 1e-8:
            raise ValueError('Dimension verification failed: ' + name)
    if abs(dimension(inst, 'Width') - item['depth']) > 1e-8:
        raise ValueError('Depth verification failed')
    tag(inst, item['key'], item['fingerprint'])
    return inst, removed


def execute(doc, base, ready, schedule_level=None, preview=True):
    created, failed = [], []
    protected = {}
    normals = erection_faces(doc, ready, protected)
    transaction = DB.Transaction(doc, 'Linked Wall Voids - preview' if preview else 'Linked Wall Voids')
    transaction.Start()
    try:
        groups = {}
        for item in ready:
            groups.setdefault(group_key(item), []).append(item)
        for group in groups.values():
            st = DB.SubTransaction(doc)
            st.Start()
            try:
                pending = []
                members = List[DB.ElementId]()
                assembly = doc.GetElement(group[0]['wall'].AssemblyInstanceId)
                for item in group:
                    actual = item
                    if 'existing' in item:
                        inst = item['existing']
                        removed = 0
                        actual['opening_face'] = inst.LookupParameter('Opening Face').AsString()
                    else:
                        item['opening_face'] = opening_face(item, normals)
                        trial = DB.SubTransaction(doc)
                        trial.Start()
                        try:
                            inst, removed = create_one(doc, base, actual, schedule_level)
                            trial.Commit()
                        except NoMaterialCut:
                            trial.RollBack()
                            actual = clip_small_wall_edge_overlap(item)
                            if actual is None:
                                raise
                            inst, removed = create_one(doc, base, actual, schedule_level)
                        except Exception:
                            if trial.GetStatus() == DB.TransactionStatus.Started:
                                trial.RollBack()
                            raise
                    members.Add(inst.Id)
                    pending.append((actual, inst, removed))
                if assembly:
                    assembly.AddMemberIds(members)
                    doc.Regenerate()
                    if any(doc.GetElement(j).AssemblyInstanceId != assembly.Id for j in members):
                        raise ValueError('Assembly membership verification failed')
                for marks in protected.values():
                    check_marks(doc, marks)
                if st.Commit() != DB.TransactionStatus.Committed:
                    raise ValueError('Revit did not commit this wall opening')
                for actual, inst, removed in pending:
                    created.append(result_row(actual, inst, removed))
            except Exception as ex:
                if st.GetStatus() == DB.TransactionStatus.Started:
                    st.RollBack()
                failed.append((number(item['source']), item.get('link_name','')+'; walls {}: '.format(', '.join(str(number(i['wall'])) for i in group))+str(ex)))
        if preview:
            transaction.RollBack()
        elif transaction.Commit() != DB.TransactionStatus.Committed:
            raise ValueError('Revit did not commit the transaction')
    except Exception:
        if transaction.GetStatus() == DB.TransactionStatus.Started:
            transaction.RollBack()
        raise
    return created, failed


def result_row(actual, inst, removed):
    return {'action': 'Add existing' if 'existing' in actual else 'Create', 'assembly': inst.AssemblyInstanceId.Value, 'opening_face': actual['opening_face'], 'source': number(actual['source']), 'void': number(inst), 'wall': number(actual['wall']), 'removed_ft3': removed, 'length_mm': round(actual['length']*304.8,3), 'height_mm': round(actual['height']*304.8,3), 'depth_mm': round(actual['depth']*304.8,3), 'projection_mm': round(actual.get('linked_plane_offset_mm',0),3), 'edge_trim_mm': round(actual.get('edge_trim_mm',0),3), 'key': actual['key'], 'link': actual.get('link_name',''), 'link_id': actual.get('link_id',0)}
