import math
from pyrevit import DB
from pyrevit.revit.db.query import get_name
from System.Collections.Generic import List


def safe_name(element):
    try:
        return get_name(element) or ''
    except Exception:
        return ''


def family_text(element):
    symbol = element.Symbol
    parts = [safe_name(element),safe_name(symbol),safe_name(symbol.Family),symbol.FamilyName]
    for key in (DB.BuiltInParameter.SYMBOL_NAME_PARAM,DB.BuiltInParameter.SYMBOL_FAMILY_NAME_PARAM):
        p = symbol.get_Parameter(key)
        if p:
            parts.append(p.AsString())
    return u' '.join(unicode(v) for v in parts if v).lower()


def horizontal(vector):
    if vector is None:
        return None
    result = DB.XYZ(vector.X,vector.Y,0)
    return result.Normalize() if result.GetLength() >= 1e-6 else None


def mark_direction(doc,mark):
    transform = mark.GetTransform()
    candidates = []
    try:
        reference = mark.HostFace
        host = doc.GetElement(reference.ElementId) if reference else None
        if host is not None and not isinstance(host,DB.RevitLinkInstance):
            face = host.GetGeometryObjectFromReference(reference)
            if isinstance(face,DB.PlanarFace):
                candidates.append(face.FaceNormal)
    except Exception:
        pass
    try:
        candidates.append(mark.FacingOrientation)
    except Exception:
        pass
    candidates.extend((transform.BasisY,transform.BasisZ,transform.BasisX))
    return next((horizontal(v) for v in candidates if horizontal(v) is not None),None)


def erection_mark(doc,assembly):
    fallback = None
    for id_ in assembly.GetMemberIds():
        element = doc.GetElement(id_)
        if not isinstance(element,DB.FamilyInstance):
            continue
        names = family_text(element)
        if 'erection' in names:
            return element
        if fallback is None and 'mark' in names:
            fallback = element
    return fallback


def align_origin(doc,assembly):
    mark = erection_mark(doc,assembly)
    if mark is None:
        return {'status':'No erection mark - origin unchanged','angle':None,'mark':None}
    direction = mark_direction(doc,mark)
    transform = assembly.GetTransform()
    current = horizontal(transform.BasisY)
    if direction is None or current is None:
        return {'status':'No horizontal mark direction - origin unchanged','angle':None,'mark':mark.Id.Value}
    target = direction.Negate()
    angle = math.atan2(target.Y,target.X)-math.atan2(current.Y,current.X)
    angle = math.atan2(math.sin(angle),math.cos(angle))
    degrees = math.degrees(angle)
    if abs(degrees) >= 0.01:
        rotation = DB.Transform.CreateRotationAtPoint(DB.XYZ.BasisZ,angle,transform.Origin)
        assembly.SetTransform(rotation.Multiply(transform))
        doc.Regenerate()
    actual = horizontal(assembly.GetTransform().BasisY)
    if actual is None or actual.DotProduct(target) < 1-1e-7:
        raise ValueError('The assembly origin did not align with the erection mark.')
    return {'status':'Aligned' if abs(degrees)>=0.01 else 'Already aligned',
            'angle':degrees,'mark':mark.Id.Value}


def create_and_align(doc,wall_records,hosted_collector):
    if doc.IsReadOnly:
        raise ValueError('Open an editable project before creating assemblies.')
    results = []
    batch = DB.TransactionGroup(doc,'BA Tools - Create Assembly and Align Origin')
    batch.Start()
    try:
        for wall,name in wall_records:
            if wall.AssemblyInstanceId != DB.ElementId.InvalidElementId:
                results.append({'wall':wall.Id.Value,'created':False,'status':'Wall already belongs to an assembly','skipped':True})
                continue
            group = DB.TransactionGroup(doc,'Create and align panel {}'.format(wall.Id.Value))
            group.Start()
            tx = None
            try:
                ids = List[DB.ElementId]([wall.Id])
                excluded = 0
                for id_ in hosted_collector(wall):
                    if id_ in ids:
                        continue
                    element = doc.GetElement(id_)
                    if element is None or element.AssemblyInstanceId != DB.ElementId.InvalidElementId:
                        excluded += 1
                        continue
                    trial = List[DB.ElementId](list(ids)+[id_])
                    if DB.AssemblyInstance.AreElementsValidForAssembly(doc,trial,DB.ElementId.InvalidElementId):
                        ids.Add(id_)
                    else:
                        excluded += 1
                if not DB.AssemblyInstance.AreElementsValidForAssembly(doc,ids,DB.ElementId.InvalidElementId):
                    raise ValueError('Revit cannot assemble this wall and its hosted elements.')
                tx = DB.Transaction(doc,'Create panel assembly')
                tx.Start()
                assembly = DB.AssemblyInstance.Create(doc,ids,wall.Category.Id)
                if tx.Commit() != DB.TransactionStatus.Committed:
                    raise ValueError('Revit could not create the assembly.')
                tx = DB.Transaction(doc,'Name assembly and align origin')
                tx.Start()
                if name and name != '<No Comment>':
                    assembly.AssemblyTypeName = name
                result = align_origin(doc,assembly)
                result.update({'wall':wall.Id.Value,'assembly':assembly.Id.Value,'name':assembly.AssemblyTypeName,
                               'created':True,'excluded_members':excluded,'skipped':False})
                if tx.Commit() != DB.TransactionStatus.Committed:
                    raise ValueError('Revit could not commit the name and origin alignment.')
                group.Assimilate()
                results.append(result)
            except Exception as error:
                if tx is not None and tx.GetStatus()==DB.TransactionStatus.Started:
                    tx.RollBack()
                if group.GetStatus()==DB.TransactionStatus.Started:
                    group.RollBack()
                results.append({'wall':wall.Id.Value,'created':False,'status':unicode(error),'skipped':False})
            finally:
                group.Dispose()
        batch.Assimilate()
    finally:
        if batch.GetStatus()==DB.TransactionStatus.Started:
            batch.RollBack()
        batch.Dispose()
    return results
