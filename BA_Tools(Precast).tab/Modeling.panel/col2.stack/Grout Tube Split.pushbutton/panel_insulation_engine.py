from pyrevit import DB, revit, forms, script
from System.Collections.Generic import List
from itertools import combinations
import math
from System import Double

EPS = 0.5 / 304.8
OVER = 25.0 / 304.8
DEFAULT_LINE_STYLE = '1_Model Line(3D View)'
VOID_OFFSET_FAMILY = 'NCP-Void(Instance)'
SETTING_FIELDS = (
    ('edge_side', 'Panel side margin', 50),
    ('base', 'Base strip height', 50),
    ('top', 'Top strip height', 320),
    ('opening', 'Opening margin', 50),
    ('sleeve_side', 'Grout sleeve side clearance', 50),
    ('sleeve_above', 'Clearance above sleeve', 150),
    ('sleeve_depth', 'Sleeve concrete depth', 75),
    ('dowel_side', 'Dowel centerline clearance per side', 75),
    ('dowel_below', 'Clearance below dowel tip', 150),
    ('dowel_depth', 'Dowel concrete depth', 50),
    ('void_margin', 'NCP-Void(Instance) margin', 100),
)

class SplitSettings(object):
    def __init__(self, values=None, line_style=DEFAULT_LINE_STYLE):
        values = values or {}
        self.line_style = line_style.strip()
        self.mm = {}
        for key,label,default in SETTING_FIELDS:
            try:
                value = float(str(values.get(key,default)).strip().replace(',','.'))
            except (ValueError, TypeError):
                raise ValueError('{} must be a number in millimeters.'.format(label))
            if math.isnan(value) or math.isinf(value) or value < 0:
                raise ValueError('{} must be zero or greater.'.format(label))
            self.mm[key] = value

    def feet(self, key):
        return self.mm[key] / 304.8

DEFAULT_SETTINGS = SplitSettings()

def solids(geometry):
    if geometry is None:
        return
    for item in geometry:
        if isinstance(item, DB.GeometryInstance):
            for body in solids(item.GetInstanceGeometry()):
                yield body
        elif isinstance(item, DB.Solid) and item.Volume > 1e-10:
            yield item

def bodies(element):
    options = DB.Options()
    options.DetailLevel = DB.ViewDetailLevel.Fine
    return list(solids(element.get_Geometry(options)))

def material(part):
    return part.get_Parameter(DB.BuiltInParameter.DPART_MATERIAL_ID_PARAM)

def wall_tubes(doc, wall):
    ids = list(wall.FindInserts(False, False, True, False))
    ids.extend(wall.GetDependentElements(DB.ElementClassFilter(DB.FamilyInstance)))
    tubes = {}
    for id_ in ids:
        inst = doc.GetElement(id_)
        if isinstance(inst, DB.FamilyInstance) and inst.Host and inst.Host.Id == wall.Id:
            if 'grout tube' in inst.Symbol.Family.Name.lower():
                tubes[id_.Value] = inst
    return [tubes[key] for key in sorted(tubes)]

def is_ncp_void(element):
    return (isinstance(element, DB.FamilyInstance)
            and element.Symbol.Family.Name.lower().split('(')[0].strip() == 'ncp-void')

def void_concrete_rects(doc, wall, frame, margin):
    ids = set(wall.FindInserts(True, False, True, True))
    ids.update(DB.InstanceVoidCutUtils.GetCuttingVoidInstances(wall))
    rectangles = []
    for id_ in sorted(ids, key=lambda i: i.Value):
        instance = doc.GetElement(id_)
        if (not isinstance(instance, DB.FamilyInstance)
                or instance.Symbol.Family.Name.lower() != VOID_OFFSET_FAMILY.lower()):
            continue
        dimensions = []
        for name in ('Length','Height'):
            parameter = instance.LookupParameter(name) or instance.Symbol.LookupParameter(name)
            if not parameter or parameter.StorageType != DB.StorageType.Double or parameter.AsDouble() <= 0:
                raise ValueError('Void {} needs a positive {} parameter.'.format(id_.Value,name))
            dimensions.append(parameter.AsDouble())
        length,height = dimensions
        transform = instance.GetTransform()
        corners = [transform.OfPoint(DB.XYZ(x,y,0)) for x in (0,length) for y in (0,height)]
        horizontal = [p.DotProduct(frame[0]) for p in corners]
        vertical = [p.DotProduct(frame[1]) for p in corners]
        rectangles.append((min(horizontal)-margin, max(horizontal)+margin,
                           min(vertical)-margin, max(vertical)+margin))
    return rectangles

def is_concrete_model_line(element, line_style):
    return (isinstance(element, DB.ModelCurve) and element.LineStyle
            and bool(line_style) and element.LineStyle.Name == line_style)

def nearby_elements(doc, element_class, low, high):
    pad = DB.XYZ(EPS,EPS,EPS)
    outline = DB.Outline(low.Subtract(pad),high.Add(pad))
    return (DB.FilteredElementCollector(doc).OfClass(element_class)
            .WhereElementIsNotElementType()
            .WherePasses(DB.BoundingBoxIntersectsFilter(outline)))

def panel_frame(wall):
    axis = wall.Location.Curve if isinstance(wall.Location, DB.LocationCurve) else None
    if not isinstance(axis,DB.Line) or abs(axis.Direction.Z) > 1e-6:
        return None
    return (axis.Direction,DB.XYZ.BasisZ,axis.Direction.CrossProduct(DB.XYZ.BasisZ).Normalize())

def boundary_face_depth(element, frame, panel_bounds):
    plane = element.SketchPlane.GetPlane()
    u,v,n = frame
    if abs(plane.Normal.DotProduct(n)) < 1-1e-8:
        return None
    depth = plane.Origin.DotProduct(n)
    (x0,x1),(y0,y1),(z0,z1) = panel_bounds
    if min(abs(depth-z0),abs(depth-z1)) > EPS:
        return None
    for p in element.GeometryCurve.Tessellate():
        x,y = p.DotProduct(u),p.DotProduct(v)
        if not (x0-EPS <= x <= x1+EPS and y0-EPS <= y <= y1+EPS):
            return None
    return depth

def wall_for_model_line(doc, element):
    box = element.get_BoundingBox(None)
    if box is None:
        return None
    matches = []
    for wall in nearby_elements(doc,DB.Wall,box.Min,box.Max):
        if wall.CrossSection != DB.WallCrossSection.Vertical:
            continue
        frame = panel_frame(wall)
        shapes = bodies(wall) if frame else []
        if shapes and boundary_face_depth(element,frame,bounds(shapes,frame)) is not None:
            matches.append(wall)
    return matches[0] if len(matches) == 1 else None

def closed_boundary_loops(curves):
    vertices, adjacency, edges = [], [], []
    loops = []
    incomplete = 0

    def vertex_id(point_):
        for i, location in enumerate(vertices):
            if location.DistanceTo(point_) < 1e-6:
                return i
        vertices.append(point_)
        adjacency.append([])
        return len(vertices)-1

    for curve in curves:
        if not curve.IsBound:
            if curve.IsCyclic:
                halves = [curve.Clone(),curve.Clone()]
                half = curve.Period/2
                halves[0].MakeBound(0,half)
                halves[1].MakeBound(half,curve.Period)
                loops.append(DB.CurveLoop.Create(List[DB.Curve](halves)))
            else:
                incomplete += 1
            continue
        start = vertex_id(curve.GetEndPoint(0))
        end = vertex_id(curve.GetEndPoint(1))
        edge_id = len(edges)
        edges.append((start,end,curve))
        adjacency[start].append(edge_id)
        adjacency[end].append(edge_id)

    remaining = set(range(len(edges)))
    while remaining:
        seed = min(remaining)
        component = set()
        stack = [seed]
        while stack:
            edge_id = stack.pop()
            if edge_id in component:
                continue
            component.add(edge_id)
            a,b,_ = edges[edge_id]
            stack.extend(adjacency[a])
            stack.extend(adjacency[b])
        remaining.difference_update(component)
        if any(len(adjacency[v]) != 2 for i in component for v in edges[i][:2]):
            incomplete += 1
            continue
        ordered = []
        vertex = edges[seed][0]
        while component:
            edge_id = next(i for i in adjacency[vertex] if i in component)
            component.remove(edge_id)
            a,b,curve = edges[edge_id]
            ordered.append(curve if a == vertex else curve.CreateReversed())
            vertex = b if a == vertex else a
        loops.append(DB.CurveLoop.Create(List[DB.Curve](ordered)))
    return loops,incomplete

def model_concrete_boundaries(doc, wall, frame, panel_bounds, line_style):
    if not line_style:
        return [],0
    box = wall.get_BoundingBox(None)
    planes = {}
    _,_,(front,back) = panel_bounds
    for element in nearby_elements(doc,DB.CurveElement,box.Min,box.Max):
        if not is_concrete_model_line(element,line_style):
            continue
        depth = boundary_face_depth(element,frame,panel_bounds)
        if depth is None:
            continue
        face_depth = front if abs(depth-front) < abs(depth-back) else back
        planes.setdefault(face_depth,[]).append(element)
    boundaries = []
    incomplete = 0
    for elements in planes.values():
        curves = [e.GeometryCurve for e in sorted(elements,key=lambda e:e.Id.Value)]
        loops,ignored = closed_boundary_loops(curves)
        for loop in loops:
            boundaries.append((loop,loop.GetPlane().Origin.DotProduct(frame[2])))
        incomplete += ignored
    return boundaries,incomplete

def sleeve_bounds(tube, frame):
    diameter = None
    for element in (tube, tube.Symbol):
        p = element.LookupParameter('Sleeve Diameter')
        if p and p.StorageType == DB.StorageType.Double and p.AsDouble() > 0:
            diameter = p.AsDouble()
            break
    if diameter is None:
        raise ValueError('Tube {} has no Sleeve Diameter.'.format(tube.Id.Value))
    sleeve = []
    for body in bodies(tube):
        if any(isinstance(face, DB.CylindricalFace)
               and abs(face.get_Radius(0).GetLength() - diameter / 2) <= EPS
               for face in body.Faces):
            sleeve.append(body)
    if not sleeve:
        raise ValueError('Could not identify sleeve geometry for tube {}.'.format(tube.Id.Value))
    return bounds(sleeve, frame)

def bounds(bodies_, frame):
    u, v, n = frame
    points = [(p.DotProduct(u), p.DotProduct(v), p.DotProduct(n))
              for body in bodies_ for edge in body.Edges for p in edge.Tessellate()]
    if not points:
        raise ValueError('No usable solid geometry was found.')
    return tuple((min(row[i] for row in points), max(row[i] for row in points)) for i in range(3))

def top_dowel_pockets(doc, wall, frame, x0, x1, wall_top, side, below):
    box = wall.get_BoundingBox(None)
    top_slab = DB.Outline(
        DB.XYZ(box.Min.X-OVER, box.Min.Y-OVER, wall_top-EPS),
        DB.XYZ(box.Max.X+OVER, box.Max.Y+OVER, wall_top+EPS))
    candidates = (DB.FilteredElementCollector(doc)
                  .OfClass(DB.FamilyInstance)
                  .WherePasses(DB.BoundingBoxIntersectsFilter(top_slab)))
    wall_bodies = None
    pockets = []
    for instance in candidates:
        family_name = instance.Symbol.Family.Name.lower()
        if 'dowel' not in family_name or 'grout tube' in family_name:
            continue
        bar_bodies = bodies(instance)
        if not bar_bodies:
            continue
        (left, right), (tip, bar_top), (front, back) = bounds(bar_bodies, frame)
        center = (left + right) / 2
        if not (x0 - EPS <= center <= x1 + EPS and tip < wall_top - EPS
                and bar_top >= wall_top - EPS):
            continue
        if wall_bodies is None:
            wall_bodies = bodies(wall)
        if not any(DB.BooleanOperationsUtils.ExecuteBooleanOperation(
                bar, panel, DB.BooleanOperationsType.Intersect).Volume > 1e-9
                for bar in bar_bodies for panel in wall_bodies):
            continue
        rect = (center - side, center + side,
                tip - below, wall_top + OVER)
        pockets.append((rect, (front+back)/2))
    return pockets

def point(frame, x, y, z):
    return frame[0].Multiply(x).Add(frame[1].Multiply(y)).Add(frame[2].Multiply(z))

def lines(frame, poly, z):
    return [DB.Line.CreateBound(point(frame, a[0], a[1], z), point(frame, b[0], b[1], z))
            for a, b in zip(poly, poly[1:] + poly[:1])]

def rect_poly(rect):
    a, b, c, d = rect
    return [(a,c), (b,c), (b,d), (a,d)]

def section_faces(solid, normal, depth):
    for face in solid.Faces:
        if (isinstance(face, DB.PlanarFace)
                and face.FaceNormal.DotProduct(normal) < -1 + 1e-8
                and abs(face.Origin.DotProduct(normal) - depth) < 1e-7):
            yield face

def extrude(loops, normal, depth):
    return DB.GeometryCreationUtilities.CreateExtrusionGeometry(
        List[DB.CurveLoop](loops), normal, depth)

def move_loop(loop, normal, distance):
    return DB.CurveLoop.CreateViaTransform(
        loop, DB.Transform.CreateTranslation(normal.Multiply(distance)))

def offset_loop(loop, normal, distance):
    sign = 1.0 if loop.IsCounterclockwise(normal) else -1.0
    return DB.CurveLoop.CreateViaOffset(loop, sign * distance, normal)

def inset_panel_profile(loop, frame, panel_bounds, settings):
    (x0,x1),(y0,y1),_ = panel_bounds
    u,v,n = frame
    side = settings.feet('edge_side')
    opening = settings.feet('opening')
    if side == opening and side <= min(settings.feet('base'),settings.feet('top')):
        return offset_loop(loop,n,-side) if side else loop
    offsets = []
    for curve in loop:
        points = curve.Tessellate()
        if any(all(abs(p.DotProduct(v)-edge) <= EPS for p in points) for edge in (y0,y1)):
            offsets.append(0.0)
        elif any(all(abs(p.DotProduct(u)-edge) <= EPS for p in points) for edge in (x0,x1)):
            offsets.append(side)
        else:
            offsets.append(opening)
    if not any(offsets):
        return loop
    inward = -1.0 if loop.IsCounterclockwise(n) else 1.0
    return DB.CurveLoop.CreateViaOffset(loop,List[Double]([inward*d for d in offsets]),n)

def insulation_masks(frame, parent_bodies, depth_plane, low_depth, high_depth, blocked_rectangles,
                     boundaries, panel_bounds, settings):
    normal = frame[2]
    origin = point(frame, 0, 0, depth_plane)
    section = DB.Plane.CreateByNormalAndOrigin(normal, origin)
    span = high_depth - low_depth
    cutters = [
        extrude([DB.CurveLoop.Create(List[DB.Curve](lines(frame, rect_poly(rect), low_depth - OVER)))],
                normal, span + 2 * OVER)
        for rect in blocked_rectangles
    ]
    for loop, loop_depth in boundaries:
        try:
            translated = move_loop(loop,normal,low_depth-OVER-loop_depth)
            cutters.append(extrude([translated],normal,span+2*OVER))
        except Exception as exc:
            raise ValueError('Check the closed model-line boundary for overlapping or crossing curves. {}'.format(exc))
    masks = []

    for body in parent_bodies:
        cut = DB.BooleanOperationsUtils.CutWithHalfSpace(body, section)
        for face in section_faces(cut, normal, depth_plane):
            loops = list(face.GetEdgesAsCurveLoops())
            outer = max(range(len(loops)), key=lambda i: extrude([loops[i]], normal, OVER).Volume)
            try:
                inset = inset_panel_profile(loops[outer],frame,panel_bounds,settings)
                mask = extrude([move_loop(inset, normal, low_depth - depth_plane)], normal, span)
                for i, loop in enumerate(loops):
                    if i == outer:
                        continue
                    margin = settings.feet('opening')
                    expanded = offset_loop(loop,normal,margin) if margin else loop
                    opening = extrude([move_loop(expanded, normal, low_depth - OVER - depth_plane)],
                                      normal, span + 2 * OVER)
                    mask = DB.BooleanOperationsUtils.ExecuteBooleanOperation(
                        mask, opening, DB.BooleanOperationsType.Difference)
                    if mask.Volume <= 1e-9:
                        break
            except Exception as exc:
                raise ValueError('Could not apply the panel or opening margin. {}'.format(exc))
            for cutter in cutters:
                if mask.Volume <= 1e-9:
                    break
                mask = DB.BooleanOperationsUtils.ExecuteBooleanOperation(
                    mask, cutter, DB.BooleanOperationsType.Difference)
            if mask.Volume > 1e-9:
                masks.append(mask)
    return masks

def layer_materials(doc, wall):
    structure = wall.WallType.GetCompoundStructure()
    layers = list(structure.GetLayers()) if structure else []
    if len(layers) != 3 or layers[0].MaterialId != layers[2].MaterialId:
        raise ValueError('Wall {} needs a three-layer sandwich type with matching concrete skins.'.format(wall.Id.Value))
    core_id = layers[1].MaterialId
    concrete_id = layers[0].MaterialId
    core, concrete = doc.GetElement(core_id), doc.GetElement(concrete_id)
    # Revit's layer function is authoritative even when a project material is
    # renamed or misspelled (for example "Rigid Insualtion"). Retain the name
    # fallback for older sandwich types whose core function is not Insulation.
    insulation_layer = (layers[1].Function == DB.MaterialFunctionAssignment.Insulation
                        or (core is not None and 'insul' in core.Name.lower()))
    if (not core or not concrete or core_id == concrete_id or not insulation_layer
            or 'concrete' not in concrete.Name.lower()):
        raise ValueError('Wall {} needs an insulation core and concrete skins. '
                         'Core: {} (function: {}); skins: {}.'.format(
                             wall.Id.Value, core.Name if core else 'unassigned',
                             layers[1].Function, concrete.Name if concrete else 'unassigned'))
    return core_id, concrete_id

def validate_panel_depths(doc, walls, settings):
    for wall in walls:
        if DB.PartUtils.HasAssociatedParts(doc,wall.Id):
            continue
        layer_materials(doc,wall)
        thickness = wall.WallType.GetCompoundStructure().GetLayers()[1].Width
        if settings.feet('sleeve_depth') > thickness+EPS and wall_tubes(doc,wall):
            raise ValueError('Sleeve concrete depth exceeds the {:.1f} mm core on wall {}.'.format(
                thickness*304.8,wall.Id.Value))
        if settings.feet('dowel_depth') > thickness+EPS:
            frame = panel_frame(wall)
            if frame:
                (left,right),(_,top),_ = bounds(bodies(wall),frame)
                dowels = top_dowel_pockets(doc,wall,frame,left,right,top,
                                          settings.feet('dowel_side'),settings.feet('dowel_below'))
                if dowels:
                    raise ValueError('Dowel concrete depth exceeds the {:.1f} mm core on wall {}.'.format(
                        thickness*304.8,wall.Id.Value))

def divide_part(doc, part, normal, origin, curves):
    ids = List[DB.ElementId]([part.Id])
    if not DB.PartUtils.ArePartsValidForDivide(doc, ids):
        raise ValueError('Revit cannot divide Part {}.'.format(part.Id.Value))
    sketch = DB.SketchPlane.Create(doc, DB.Plane.CreateByNormalAndOrigin(normal, origin))
    DB.PartUtils.DivideParts(doc, ids, List[DB.ElementId](), List[DB.Curve](curves), sketch.Id)
    doc.Regenerate()
    children = DB.PartUtils.GetAssociatedParts(doc, part.Id, False, False)
    if len(children) < 2:
        raise ValueError('Revit did not split Part {}.'.format(part.Id.Value))
    return [doc.GetElement(i) for i in children]

def pocket_depth(rect, center, z0, z1, concrete_depth):
    if center <= (z0 + z1) / 2:
        return rect, z0, z0 + concrete_depth
    return rect, z1 - concrete_depth, z1

def split_core_depth(doc, core, frame, panel_bounds, pockets):
    if not pockets:
        return [core]
    (x0,x1), (y0,y1), (z0,z1) = panel_bounds
    # Opposite-face pockets can produce the same plane with tiny floating-point
    # differences. Revit merges coincident planes, so count each plane only once.
    candidates = sorted(d for _, lo, hi in pockets for d in (lo, hi)
                        if z0+EPS < d < z1-EPS)
    cuts = []
    for depth in candidates:
        if not cuts or depth - cuts[-1] > 1e-7:
            cuts.append(depth)
    if not cuts:
        return [core]
    y_mid = (y0+y1)/2
    view = doc.ActiveView
    if not isinstance(view,(DB.ViewPlan,DB.ViewSection,DB.View3D)):
        view = next((v for v in DB.FilteredElementCollector(doc).OfClass(DB.ViewPlan)
                     if not v.IsTemplate), None)
    if view is None:
        raise ValueError('Open a model view to split the core thickness.')
    references = List[DB.ElementId]()
    for i, depth in enumerate(cuts, 1):
        ref = doc.Create.NewReferencePlane(point(frame,x0-OVER,y_mid,depth),
                                           point(frame,x1+OVER,y_mid,depth),frame[1],view)
        ref.Name = 'Grout Tube Split - Core {} - Depth {}'.format(core.Id.Value,i)
        ref.Pinned = True
        references.Add(ref.Id)
    ids = List[DB.ElementId]([core.Id])
    if not DB.PartUtils.ArePartsValidForDivide(doc, ids):
        raise ValueError('Revit cannot divide the insulation through its thickness.')
    plane = DB.Plane.CreateByNormalAndOrigin(frame[1],point(frame,0,y_mid,0))
    sketch = DB.SketchPlane.Create(doc,plane)
    DB.PartUtils.DivideParts(doc,ids,references,List[DB.Curve](),sketch.Id)
    doc.Regenerate()
    children = DB.PartUtils.GetAssociatedParts(doc,core.Id,False,False)
    if len(children) < len(cuts)+1:
        raise ValueError('Revit did not create all of the core depth layers.')
    return [doc.GetElement(i) for i in children]

def mask_volume(shapes, masks):
    return sum(DB.BooleanOperationsUtils.ExecuteBooleanOperation(
        shape, mask, DB.BooleanOperationsType.Intersect).Volume for shape in shapes for mask in masks)

def assign_concrete(part, concrete_mat):
    original = part.get_Parameter(DB.BuiltInParameter.DPART_MATERIAL_BY_ORIGINAL)
    if not original or original.IsReadOnly or not original.Set(0):
        raise ValueError('Cannot override the concrete pocket material.')
    pmat = material(part)
    if pmat.IsReadOnly or not pmat.Set(concrete_mat) or pmat.AsElementId() != concrete_mat:
        raise ValueError('Could not assign the panel concrete material.')

def classify_slab(doc, slab, frame, parent_bodies, section_depth, rects, boundaries,
                  concrete_mat, stats, panel_bounds, settings):
    shapes = bodies(slab)
    _,_,(lo,hi) = bounds(shapes, frame)
    mask_lo = lo-OVER
    masks = insulation_masks(frame,parent_bodies,section_depth,mask_lo,hi+OVER,rects,boundaries,
                             panel_bounds,settings)
    volume = sum(s.Volume for s in shapes)
    insulated = mask_volume(shapes,masks)
    tol = max(5e-8,volume*1e-5)
    parts = [slab]
    if tol < insulated < volume-tol:
        sketch_depth = (lo+hi)/2
        curves = []
        for mask in masks:
            for face in section_faces(mask,frame[2],mask_lo):
                for loop in face.GetEdgesAsCurveLoops():
                    curves.extend(move_loop(loop,frame[2],sketch_depth-mask_lo))
        if not curves:
            raise ValueError('No insulation boundary was found for Part {}.'.format(slab.Id.Value))
        parts = divide_part(doc,slab,frame[2],point(frame,0,0,sketch_depth),curves)
    total = 0.0
    for part in parts:
        shapes = bodies(part)
        vol = sum(s.Volume for s in shapes)
        if vol <= 1e-9:
            raise ValueError('A divided Part has no measurable volume.')
        total += vol
        overlap = mask_volume(shapes,masks)
        tol = max(5e-8,vol*1e-5)
        if abs(overlap-vol) <= tol:
            stats['insulation_parts'] += 1
            stats['insulation_m3'] += vol * 0.028316846592
        elif overlap <= tol:
            assign_concrete(part,concrete_mat)
            stats['solid_parts'] += 1
            stats['concrete_m3'] += vol * 0.028316846592
        else:
            raise ValueError('Revit produced a Part crossing a solid zone boundary.')
    if abs(total-volume) > max(1e-7,volume*1e-5):
        raise ValueError('The divided Parts do not account for the insulation layer volume.')
    return total

def split_wall(doc, wall, tubes, settings=DEFAULT_SETTINGS):
    frame = panel_frame(wall)
    if not frame:
        raise ValueError('Wall {} must be straight and vertical.'.format(wall.Id.Value))
    if wall.CrossSection != DB.WallCrossSection.Vertical:
        raise ValueError('Wall {} is slanted or tapered.'.format(wall.Id.Value))
    if DB.PartUtils.HasAssociatedParts(doc,wall.Id):
        raise ValueError('Wall {} already has Parts. Existing work was left in place.'.format(wall.Id.Value))
    src_ids = List[DB.ElementId]([wall.Id])
    if not DB.PartUtils.AreElementsValidForCreateParts(doc,src_ids):
        raise ValueError('Wall {} cannot be converted to Parts.'.format(wall.Id.Value))
    core_mat, concrete_mat = layer_materials(doc,wall)
    sleeve_depth = settings.feet('sleeve_depth')
    dowel_depth = settings.feet('dowel_depth')
    sleeves = [sleeve_bounds(tube,frame) for tube in tubes] if sleeve_depth else []
    void_rects = void_concrete_rects(doc,wall,frame,settings.feet('void_margin'))
    wall_bounds = bounds(bodies(wall),frame)
    boundaries, incomplete = model_concrete_boundaries(doc,wall,frame,wall_bounds,settings.line_style)
    (wall_left, wall_right), (_, wall_top), _ = wall_bounds
    dowel_pockets = []
    if dowel_depth:
        dowel_pockets = top_dowel_pockets(doc,wall,frame,wall_left,wall_right,wall_top,
                                         settings.feet('dowel_side'),settings.feet('dowel_below'))
    DB.PartUtils.CreateParts(doc,src_ids)
    doc.Regenerate()
    parts = [doc.GetElement(i) for i in DB.PartUtils.GetAssociatedParts(doc,wall.Id,False,False)]
    cores = [p for p in parts if material(p) and material(p).AsElementId() == core_mat]
    if len(cores) != 1:
        raise ValueError('Wall {} did not produce a single insulation layer.'.format(wall.Id.Value))
    core = cores[0]
    parent_bodies = bodies(core)
    panel_bounds = bounds(parent_bodies,frame)
    (x0,x1),(y0,y1),(z0,z1) = panel_bounds
    for pockets_, depth, name in ((sleeves,sleeve_depth,'Sleeve'),(dowel_pockets,dowel_depth,'Dowel')):
        if pockets_ and depth > z1-z0+EPS:
            raise ValueError('{} concrete depth exceeds the {:.1f} mm core on wall {}.'.format(
                name,(z1-z0)*304.8,wall.Id.Value))
    sleeve_depth = min(sleeve_depth,z1-z0)
    dowel_depth = min(dowel_depth,z1-z0)
    clearance = settings.feet('sleeve_side')
    parent_volume = sum(s.Volume for s in parent_bodies)
    pockets = []
    for (a,b),(c,d),(front,back) in sleeves:
        a,b,c,d = a-clearance,b+clearance,c,d+settings.feet('sleeve_above')
        if min(x1,b)-max(x0,a) <= EPS or min(y1,d)-max(y0,c) <= EPS:
            raise ValueError('A sleeve has no solid zone inside wall {}.'.format(wall.Id.Value))
        a = x0-OVER if a <= x0+EPS else a
        b = x1+OVER if b >= x1-EPS else b
        c = y0-OVER if c <= y0+EPS else c
        d = y1+OVER if d >= y1-EPS else d
        pockets.append(pocket_depth((a,b,c,d),(front+back)/2,z0,z1,sleeve_depth))
    pockets.extend(pocket_depth(rect,center,z0,z1,dowel_depth)
                   for rect,center in dowel_pockets)
    bands = [(x0-OVER,x1+OVER,y0-OVER,y0+settings.feet('base')),
             (x0-OVER,x1+OVER,y1-settings.feet('top'),y1+OVER)]
    bands.extend(void_rects)
    section_depth = (z0+z1)/2
    slabs = split_core_depth(doc,core,frame,panel_bounds,pockets)
    stats = {'wall':wall.Id.Value,'tubes':len(tubes),'top_dowels':len(dowel_pockets),
             'voids':len(void_rects),
             'model_boundaries':len(boundaries),'open_boundaries':incomplete,
             'solid_parts':0,'insulation_parts':0,'concrete_m3':0.0,'insulation_m3':0.0}
    total = 0.0
    for slab in slabs:
        _,_,(lo,hi) = bounds(bodies(slab),frame)
        slab_depth = (lo+hi)/2
        rects = bands + [rect for rect, start, end in pockets if start < slab_depth < end]
        total += classify_slab(doc,slab,frame,parent_bodies,section_depth,rects,boundaries,
                               concrete_mat,stats,panel_bounds,settings)
    if not (stats['solid_parts'] or stats['insulation_parts']) or abs(total-parent_volume) > max(1e-7,parent_volume*1e-5):
        raise ValueError('The divided Parts do not account for the insulation layer volume.')
    return stats

def merge_same_material_parts(doc, part_ids, expected_material, assembly):
    def try_merge(ids):
        source_ids = List[DB.ElementId](ids)
        if not DB.PartUtils.ArePartsValidForMerge(doc, source_ids):
            return None
        attempt = DB.SubTransaction(doc)
        attempt.Start()
        try:
            if assembly:
                members = List[DB.ElementId](
                    [i for i in ids if doc.GetElement(i).AssemblyInstanceId == assembly.Id])
                if members.Count:
                    assembly.RemoveMemberIds(members)
            maker = DB.PartUtils.CreateMergedPart(doc, source_ids)
            doc.Regenerate()
            generated = list(maker.GetDependentElements(DB.ElementClassFilter(DB.Part)))
            if len(generated) != 1:
                return None
            merged = doc.GetElement(generated[0])
            if material(merged).AsElementId() != expected_material:
                return None
            if attempt.Commit() != DB.TransactionStatus.Committed:
                raise ValueError('Revit could not commit a Part merge.')
            return generated[0]
        finally:
            if attempt.GetStatus() == DB.TransactionStatus.Started:
                attempt.RollBack()

    while len(part_ids) > 1:
        clusters = DB.PartUtils.FindMergeableClusters(doc, List[DB.ElementId](part_ids))
        merged_ids = None
        for cluster in clusters:
            ids = sorted(cluster, key=lambda i: i.Value)
            if len(ids) < 2:
                continue
            candidates = [tuple(ids)]
            if len(ids) > 2:
                candidates.extend(combinations(ids, 2))
            for candidate in candidates:
                merged = try_merge(candidate)
                if merged is not None:
                    part_ids = [i for i in part_ids if i not in candidate] + [merged]
                    merged_ids = merged
                    break
            if merged_ids is not None:
                break
        if merged_ids is None:
            break
    return part_ids

def finish_panel(doc, wall):
    insulation_mat, concrete_mat = layer_materials(doc, wall)
    assembly = doc.GetElement(wall.AssemblyInstanceId)
    concrete_ids, insulation_ids = [], []
    for id_ in DB.PartUtils.GetAssociatedParts(doc, wall.Id, False, True):
        part = doc.GetElement(id_)
        if part.Excluded:
            continue
        owner = part.AssemblyInstanceId
        if owner != DB.ElementId.InvalidElementId and (not assembly or owner != assembly.Id):
            raise ValueError('Part {} belongs to a different assembly.'.format(id_.Value))
        part_material = material(part)
        mat_id = part_material.AsElementId() if part_material else None
        if mat_id == concrete_mat:
            concrete_ids.append(id_)
        elif mat_id == insulation_mat:
            insulation_ids.append(id_)
        else:
            raise ValueError('Part {} has an unexpected material. Check the panel Parts.'.format(id_.Value))
    if not concrete_ids and not insulation_ids:
        raise ValueError('Wall {} has no active Parts.'.format(wall.Id.Value))
    concrete_ids = merge_same_material_parts(doc, concrete_ids, concrete_mat, assembly)
    insulation_ids = merge_same_material_parts(doc, insulation_ids, insulation_mat, assembly)
    final_ids = concrete_ids + insulation_ids
    add_ids = List[DB.ElementId]()
    if assembly:
        for id_ in final_ids:
            if doc.GetElement(id_).AssemblyInstanceId != assembly.Id:
                add_ids.Add(id_)
        if add_ids.Count:
            if not DB.AssemblyInstance.AreElementsValidForAssembly(doc, add_ids, assembly.Id):
                raise ValueError('Revit cannot add the final Parts to assembly {}.'.format(assembly.Id.Value))
            assembly.AddMemberIds(add_ids)
            doc.Regenerate()
        if any(doc.GetElement(i).AssemblyInstanceId != assembly.Id for i in final_ids):
            raise ValueError('Revit did not add every final Part to assembly {}.'.format(assembly.Id.Value))
    return {'concrete_parts':len(concrete_ids), 'insulation_parts':len(insulation_ids),
            'added_parts':add_ids.Count, 'has_assembly':bool(assembly)}

TITLE = 'Grout Tube Split'

def selected_walls(doc, selection, line_style=DEFAULT_LINE_STYLE):
    walls = {}
    unexpected = []
    for element in selection:
        if isinstance(element, DB.Wall):
            walls[element.Id.Value] = element
        elif isinstance(element, DB.AssemblyInstance):
            for id_ in element.GetMemberIds():
                member = doc.GetElement(id_)
                if isinstance(member, DB.Wall):
                    walls[member.Id.Value] = member
        elif (isinstance(element, DB.FamilyInstance) and isinstance(element.Host, DB.Wall)
              and 'grout tube' in element.Symbol.Family.Name.lower()):
            walls[element.Host.Id.Value] = element.Host
        elif is_ncp_void(element):
            hosts = list(DB.InstanceVoidCutUtils.GetElementsBeingCut(element))
            if isinstance(element.Host, DB.Wall):
                hosts.append(element.Host.Id)
            for id_ in hosts:
                host = doc.GetElement(id_)
                if isinstance(host, DB.Wall):
                    walls[host.Id.Value] = host
        elif is_concrete_model_line(element,line_style):
            wall = wall_for_model_line(doc,element)
            if wall is None:
                raise ValueError('Model line {} must lie on the face of one precast panel.'.format(element.Id.Value))
            walls[wall.Id.Value] = wall
        else:
            unexpected.append(str(element.Id.Value))
    if unexpected:
        raise ValueError('Select wall panels, their assemblies, grout tubes, NCP-Void instances, or concrete model lines.'
                         '\nOther selected elements: {}.'.format(', '.join(unexpected)))
    if not walls:
        raise ValueError('Select a precast panel wall, its assembly, a grout tube, an NCP-Void instance, or a concrete model line.')
    return [walls[key] for key in sorted(walls)]

def run(settings=DEFAULT_SETTINGS, confirm=True, selection=None):
    doc = revit.doc
    if doc.IsReadOnly:
        raise ValueError('Open an editable project before creating Parts.')
    jobs = []
    if selection is None:
        selection = revit.get_selection()
    for wall in selected_walls(doc,selection,settings.line_style):
        layer_materials(doc, wall)
        existing = DB.PartUtils.HasAssociatedParts(doc, wall.Id)
        jobs.append((wall, existing, [] if existing else wall_tubes(doc, wall)))
    count = sum(len(tubes) for _, _, tubes in jobs) if settings.feet('sleeve_depth') else 0
    existing_count = sum(1 for _, existing, _ in jobs if existing)
    if confirm and not forms.alert(
        'Process {} panel(s)? {} already have Parts and will use their current split.\n'
        'Merge concrete Parts where Revit permits and add the final Parts to each existing assembly.\n\n'
        'Solid concrete within the insulation layer:\n'
        '  50 mm along the panel sides and base, and around openings\n'
        '  100 mm around NCP-Void(Instance), through the full core depth\n'
        '  Full core depth inside closed 1_Model Line(3D View) boundaries\n'
        '  320 mm down from the panel top\n'
        '  Sleeve pockets: 75 mm concrete and 25 mm insulation through the core\n'
        '  50 mm on each side and 150 mm above each sleeve\n'
        '  Top dowel pockets: 50 mm concrete and 50 mm insulation through the core\n'
        '  75 mm each side of top dowel centers and 150 mm below their tips\n\n'
        'All other areas of the core stay as insulation.'.format(len(jobs),existing_count),
        title=TITLE, yes=True, no=True):
        return

    tx = DB.Transaction(doc,TITLE)
    if tx.Start() != DB.TransactionStatus.Started:
        raise ValueError('Revit could not start the Parts transaction.')
    try:
        results = []
        dowel_count = 0
        void_count = 0
        boundary_count = 0
        open_count = 0
        for wall, existing, tubes in jobs:
            if not existing:
                split = split_wall(doc,wall,tubes,settings)
                dowel_count += split['top_dowels']
                void_count += split['voids']
                boundary_count += split['model_boundaries']
                open_count += split['open_boundaries']
            results.append((wall.Id.Value, finish_panel(doc, wall)))
        if tx.Commit() != DB.TransactionStatus.Committed:
            raise ValueError('Revit did not commit the Parts transaction.')
    finally:
        if tx.GetStatus() == DB.TransactionStatus.Started:
            tx.RollBack()
    view_note = ('\n\nSet the view\'s Parts Visibility to Show Parts. '
                 'If the panel is temporarily isolated, reset Temporary Hide/Isolate to see the new Parts.')
    message = ('Processed {} panel(s). New splits covered {} grout tube(s), {} top dowel(s), and {} void(s).\n'
               'Closed model-line concrete zones: {}\n'
               'Final concrete Parts: {}\nFinal insulation Parts: {}\nAdded to assemblies: {}').format(
        len(jobs), count, dowel_count, void_count, boundary_count,
        sum(r['concrete_parts'] for _, r in results),
        sum(r['insulation_parts'] for _, r in results), sum(r['added_parts'] for _, r in results))
    if open_count:
        message += '\n\nIgnored {} open or branched model-line boundary group(s).'.format(open_count)
    separate = [str(i) for i, r in results if r['concrete_parts'] > 1]
    if separate:
        message += '\n\nRevit kept multiple concrete Parts on wall(s) {}.'.format(', '.join(separate))
    unassigned = [str(i) for i, r in results if not r['has_assembly']]
    if unassigned:
        message += '\n\nWall(s) {} have no existing assembly.'.format(', '.join(unassigned))
    forms.alert(message + view_note, title=TITLE)

if __name__ == '__main__':
    try:
        run()
    except Exception as exc:
        script.get_logger().debug('Grout Tube Split failed', exc_info=True)
        forms.alert(str(exc), title=TITLE)
