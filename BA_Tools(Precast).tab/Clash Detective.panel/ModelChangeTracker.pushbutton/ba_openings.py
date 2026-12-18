# -*- coding: utf-8 -*-
"""Opening comparison in host millimetres. No transactions or model writes."""
import math
from pyrevit.api import DB

def links(doc):
    return dict((i.UniqueId,i) for i in DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance))

from pyrevit.api import DB
from System.Collections.Generic import List
def physical(d,bounds_check=True):
    cats=List[DB.ElementId]()
    for cat in d.Settings.Categories:
        if cat.CategoryType==DB.CategoryType.Model and cat.Parent is None and int(cat.Id.Value)<0 and cat.Id.Value not in (int(DB.BuiltInCategory.OST_RvtLinks),int(DB.BuiltInCategory.OST_Lines),int(DB.BuiltInCategory.OST_Cameras),int(DB.BuiltInCategory.OST_Views)):
            cats.Add(cat.Id)
    big=DB.XYZ(1.e7,1.e7,1.e7)
    elements=DB.FilteredElementCollector(d).WhereElementIsNotElementType().WhereElementIsViewIndependent().WherePasses(DB.ElementMulticategoryFilter(cats))
    if bounds_check:elements.WherePasses(DB.BoundingBoxIntersectsFilter(DB.Outline(big.Negate(),big)))
    return elements

_catalogs={}
def identify(d,e,types):
    tid=e.GetTypeId()
    key=(tid.Value,e.Category.Id.Value,isinstance(e,DB.FamilyInstance))
    if key not in types:
        if key[2] and e.Symbol is not None:
            f=e.Symbol.Family
            types[key]=(f.UniqueId,f.Name)
        else:
            typ=d.GetElement(tid)
            name=e.Category.Name
            if isinstance(typ,DB.ElementType) and typ.FamilyName and typ.FamilyName!=name:
                name+=u' / '+typ.FamilyName
            types[key]=(u'sys|{}|{}'.format(key[1],name),name)
    return types[key]

def families(link):
    d=link.GetLinkDocument()
    if d is None:return {}
    if d not in _catalogs:
        types={}
        out={}
        for e in physical(d):
            if e.Category is None:continue
            fid,family=identify(d,e,types)
            out[fid]=family
        _catalogs[d]=out
    return dict(_catalogs[d])

def opening(name):
    name=name.lower().replace('-', '').replace(' ', '').replace('_','')
    return any(t in name for t in ('opening','cutout','void','sleeve','penetration','blockout'))

def mm(p):
    return [round(q*304.8,5) for q in (p.X,p.Y,p.Z)]

def bounds(points):
    return [[fn(p[i] for p in points) for i in range(3)] for fn in (min,max)]

def corners(b,t):
    return [mm(t.OfPoint(b.Transform.OfPoint(DB.XYZ(x,y,z))))
            for x in (b.Min.X,b.Max.X) for y in (b.Min.Y,b.Max.Y) for z in (b.Min.Z,b.Max.Z)]

def vertices(geo,t):
    for g in geo:
        if isinstance(g,DB.GeometryInstance):
            for p in vertices(g.GetInstanceGeometry(),t):
                yield p
        elif isinstance(g,DB.Solid) and g.Faces.Size and abs(g.Volume)>1.e-9:
            for edge in g.Edges:
                for point in edge.Tessellate():
                    yield mm(t.OfPoint(point))

def surface(geo,t,limit):
    # Indexed triangles use host millimetres, with no live API objects in snapshots.
    points,indices,lookup=[],[],{}
    def walk(items):
        for g in items:
            if isinstance(g,DB.GeometryInstance):
                walk(g.GetInstanceGeometry())
            elif isinstance(g,DB.Solid) and g.Faces.Size and abs(g.Volume)>1.e-9:
                for face in g.Faces:
                    mesh=face.Triangulate(0.25)
                    try:
                        if len(indices)+3*mesh.NumTriangles>limit*3:
                            raise ValueError('Preview exceeds triangle limit')
                        for i in range(mesh.NumTriangles):
                            tri=mesh.get_Triangle(i)
                            for j in range(3):
                                p=tuple(mm(t.OfPoint(tri.get_Vertex(j))))
                                if p not in lookup:
                                    lookup[p]=len(points)
                                    points.append(list(p))
                                indices.append(lookup[p])
                    finally:
                        mesh.Dispose()
    walk(geo)
    return [points,indices] if indices else None

def assembly_shapes(doc,labels):
    opts=DB.Options()
    opts.DetailLevel=DB.ViewDetailLevel.Medium
    shapes=[]
    skipped=0
    for label in labels:
        assembly=doc.GetElement(DB.ElementId(int(label.rsplit('[',1)[1][:-1])))
        if not isinstance(assembly,DB.AssemblyInstance):
            skipped+=1
            continue
        found=False
        for mid in assembly.GetMemberIds():
            wall=doc.GetElement(mid)
            if not isinstance(wall,DB.Wall):
                continue
            try:
                shape=surface(wall.get_Geometry(opts),DB.Transform.Identity,18000)
                if shape:
                    shapes.append(shape)
                    found=True
            except Exception:
                skipped+=1
        if not found: skipped+=1
    return shapes,skipped

def record(e,t,opts,mesh=True):
    pts = []
    try:
        geo=e.get_Geometry(opts)
        pts = list(vertices(geo,t))
    except Exception:
        pass
    source = 'Solid'
    if not pts:
        box = e.get_BoundingBox(None)
        if box is None:
            raise ValueError('No geometry for opening {0}'.format(e.Id))
        pts = corners(box,t)
        source = 'Box estimate'
    lo,hi = bounds(pts)
    shape=None
    if mesh and source=='Solid':
        try:
            shape=surface(geo,t,2500)
        except Exception:
            pass
    dims = {}
    for obj in (e,e.Symbol):
        for p in obj.Parameters:
            key = p.Definition.Name.strip().lower()
            if key in ('height','width','depth','length','diameter','radius','thickness','opening width','opening height','opening diameter') and key not in dims and p.HasValue and p.StorageType==DB.StorageType.Double:
                dims[key]=round(p.AsDouble()*304.8,5)
    pos = mm(t.OfPoint(e.Location.Point)) if isinstance(e.Location,DB.LocationPoint) else None
    return dict(id=str(e.Id), family=e.Symbol.FamilyName, typ=e.Name, lo=lo,hi=hi,
                center=[(x+y)*0.5 for x,y in zip(lo,hi)],params=dims,source=source,point=pos,mesh=shape)

def fast_record(e,t,family,b):
    lo,hi=bounds(corners(b,t))
    point=None
    location=e.Location
    if isinstance(location,DB.LocationPoint):
        point=mm(t.OfPoint(location.Point))
    dims={}
    for name in ('RBS_PIPE_DIAMETER_PARAM','RBS_CURVE_DIAMETER_PARAM','RBS_CURVE_WIDTH_PARAM','RBS_CURVE_HEIGHT_PARAM','CURVE_ELEM_LENGTH'):
        code=getattr(DB.BuiltInParameter,name,None)
        if code is None:continue
        p=e.get_Parameter(code)
        if p and p.HasValue and p.StorageType==DB.StorageType.Double:
            dims[name.replace('RBS_','').replace('_PARAM','').lower()]=round(p.AsDouble()*304.8,5)
    return dict(id=str(e.Id),family=family,typ=e.Name or e.Category.Name,lo=lo,hi=hi,
                center=[(a+b)*.5 for a,b in zip(lo,hi)],params=dims,source='Box estimate',point=point,mesh=None)

def scan(link,chosen):
    rows={}
    for _ in scan_steps(link,chosen,rows):pass
    return rows

def scan_steps(link,chosen,rows,automatic=False,whole=False):
    d=link.GetLinkDocument()
    if d is None:raise ValueError('Link unloaded. Reload it before comparing.')
    t=link.GetTotalTransform()
    opts=DB.Options()
    opts.DetailLevel=DB.ViewDetailLevel.Medium
    types={}
    accepted=set(chosen)
    # Snapshot IDs before yielding. Revit iterators cannot cross idle callbacks.
    if automatic:
        categories=set()
        if not whole:
            for fid in accepted:
                if fid.startswith('sys|'):categories.add(int(fid.split('|')[1]))
                else:
                    f=d.GetElement(fid)
                    if not isinstance(f,DB.Family) or f.FamilyCategory is None:
                        categories.clear()
                        break
                    categories.add(f.FamilyCategory.Id.Value)
        if categories:
            catids=List[DB.ElementId]()
            for code in categories:catids.Add(DB.ElementId(code))
            ids=DB.FilteredElementCollector(d).WhereElementIsNotElementType().WhereElementIsViewIndependent().WherePasses(DB.ElementMulticategoryFilter(catids)).ToElementIds()
        else:ids=physical(d,bounds_check=False).ToElementIds()
        big=DB.XYZ(1.e7,1.e7,1.e7)
        bounds_filter=DB.BoundingBoxIntersectsFilter(DB.Outline(big.Negate(),big))
        yield None
        elements=(d.GetElement(i) for i in ids)
    else:elements=physical(d)
    for n,e in enumerate(elements):
        if automatic and n%48==0:
            yield None
        if e is None:raise ValueError('Linked model changed during scan.')
        if e.Category is None:continue
        fid,family=identify(d,e,types)
        if not whole and fid not in accepted:continue
        if automatic and not bounds_filter.PassesFilter(e):continue
        if isinstance(e,DB.FamilyInstance) and opening(family):
            if automatic:yield None
            row=record(e,t,opts,not automatic)
        else:
            b=e.get_BoundingBox(None)
            if b is None:continue
            row=fast_record(e,t,family,b)
        row['fid']=fid
        row['category']=e.Category.Name
        row['typeId']=str(e.GetTypeId())
        if isinstance(e,DB.FamilyInstance):
            xf=e.GetTransform()
            row['axis']=[round(q,6) for v in (xf.BasisX,xf.BasisY) for q in mm(t.OfVector(v))]
        if isinstance(e.Location,DB.LocationCurve) and e.Location.Curve and e.Location.Curve.IsBound:
            row['ends']=sorted(mm(t.OfPoint(e.Location.Curve.GetEndPoint(i))) for i in (0,1))
        rows[e.UniqueId]=row

def current_surface(doc,r):
    link=doc.GetElement(r['_linkId'])
    if not link or not link.GetLinkDocument():return None
    e=link.GetLinkDocument().GetElement(r['uid'])
    if not e:return None
    opts=DB.Options()
    opts.DetailLevel=DB.ViewDetailLevel.Medium
    return surface(e.get_Geometry(opts),link.GetTotalTransform(),9000)

def wall_faces(e,opts):
    # Use the large planar skin faces to keep real opening silhouettes in the ghost.
    pts,idx=[],[]
    for solid in e.get_Geometry(opts):
        if not isinstance(solid,DB.Solid) or not solid.Faces.Size:continue
        for f in solid.Faces:
            if not isinstance(f,DB.PlanarFace) or f.Area<2.:continue
            m=f.Triangulate(.1)
            try:
                if m.NumTriangles>950:continue
                base=len(pts)
                pts.extend([p.X*304.8,p.Y*304.8,p.Z*304.8] for p in m.Vertices)
                for i in range(m.NumTriangles):
                    triangle=m.get_Triangle(i)
                    idx.extend([base+int(triangle.get_Index(0)),base+int(triangle.get_Index(1)),base+int(triangle.get_Index(2))])
            finally:m.Dispose()
    return (pts,idx) if idx else None

def ghost_host(doc):
    opts=DB.Options()
    opts.DetailLevel=DB.ViewDetailLevel.Coarse
    result=[]
    count=0
    # Group by host member so the selected wall can be drawn in orange.
    codes=('OST_Walls','OST_Floors','OST_Roofs','OST_StructuralColumns','OST_Columns','OST_StructuralFraming','OST_StructuralFoundation','OST_Stairs')
    cats=List[DB.ElementId]()
    for code in codes:cats.Add(DB.ElementId(getattr(DB.BuiltInCategory,code)))
    for e in DB.FilteredElementCollector(doc).WhereElementIsNotElementType().WherePasses(DB.ElementMulticategoryFilter(cats)):
        try:
            b=e.get_BoundingBox(None)
            if b is None:continue
            lo=[b.Min.X*304.8,b.Min.Y*304.8,b.Min.Z*304.8]
            hi=[b.Max.X*304.8,b.Max.Y*304.8,b.Max.Z*304.8]
            skin=None
            if count<80000 and isinstance(e,(DB.Wall,DB.Floor)):
                try:skin=wall_faces(e,opts)
                except Exception:pass
            if skin:count+=len(skin[1])
            result.append((str(e.AssemblyInstanceId),(lo,hi,skin)))

        except Exception:continue
    return result,False

def panels(doc):
    out=[]
    for _ in panel_steps(doc,out):pass
    return out

def panel_steps(doc,out):
    for aid in DB.FilteredElementCollector(doc).OfClass(DB.AssemblyInstance).ToElementIds():
        yield None
        a=doc.GetElement(aid)
        if not a:continue
        for mid in a.GetMemberIds():
            wall=doc.GetElement(mid)
            if not isinstance(wall,DB.Wall):
                continue
            b=wall.get_BoundingBox(None)
            if not b:
                continue
            lo,hi=bounds(corners(b,DB.Transform.Identity))
            axis=None
            line=wall.Location.Curve
            if isinstance(line,DB.Line):
                axis=[line.Direction.X,line.Direction.Y,wall.Width*304.8]
            out.append((a.Name,str(a.Id),lo,hi,axis))


def affected(row, walls):
    if not row:
        return []
    matches=set()
    for name,wid,lo,hi,axis in walls:
        if any(hi[i]<row['lo'][i]-1 or lo[i]>row['hi'][i]+1 for i in range(3)):
            continue
        if axis:
            # Project the opening onto the wall normal for rotated panels.
            nx,ny=-axis[1],axis[0]
            gap=abs(nx*(row['center'][0]-(hi[0]+lo[0])/2.)+ny*(row['center'][1]-(hi[1]+lo[1])/2.))
            extent=abs(nx)*(row['hi'][0]-row['lo'][0])+abs(ny)*(row['hi'][1]-row['lo'][1])
            if gap>(axis[2]+extent)/2.+1:
                continue
        matches.add(name+u' ['+wid+u']')
    return sorted(matches)

def compare(old,new,tol,walls):
    changes=[]
    for uid in sorted(set(old)|set(new)):
        x,y=old.get(uid),new.get(uid)
        flags=[]
        notes=[]
        if not x or not y:
            flags=['Added' if y else 'Deleted']
        else:
            def different(a,b):
                return abs(a-b)+0.00001>=tol
            delta=[b-a for a,b in zip(x['point'] or x['center'],y['point'] or y['center'])]
            length=math.sqrt(sum(d*d for d in delta))
            if different(length,0):
                flags.append('Moved')
                notes.append(u'XYZ delta  '+u', '.join(u'{0:+.2f}'.format(v) for v in delta))
            for k in sorted(set(x['params'])|set(y['params'])):
                a,b=x['params'].get(k),y['params'].get(k)
                if a is None or b is None or different(a,b):
                    notes.append(u'{0}  {1} to {2}'.format(k,a,b))
                    if 'Resized' not in flags: flags.append('Resized')
            if any(different(x['hi'][i]-x['lo'][i],y['hi'][i]-y['lo'][i]) for i in range(3)):
                flags.append('Extents')
            if (x['family'],x['typ'],x['source'])!=(y['family'],y['typ'],y['source']):
                flags.append('Modified')
            if any(k in x and x[k]!=y.get(k) for k in ('typeId','axis')) and 'Modified' not in flags:
                flags.append('Modified')
            if 'ends' in x and 'ends' in y and not flags:
                if any(different(a,b) for p,q in zip(x['ends'],y['ends']) for a,b in zip(p,q)):
                    flags.append('Moved')
            if not flags and any(different(x[k][i],y[k][i]) for k in ('lo','hi') for i in range(3)):
                flags.append('Edge')
        if flags:
            before=x['panels'] if x and 'panels' in x else affected(x,walls)
            after=affected(y,walls)
            changes.append(dict(uid=uid,old=x,new=y,kind=' + '.join(flags),notes=' | '.join(notes),
                                before=before,after=after,impact=sorted(set(before+after))))
    return changes

def pipe_routes(doc,rows):
    # Use only compared instance IDs, even when the same link is placed twice.
    result={}
    loaded=links(doc)
    codes=set(int(code) for code in (DB.BuiltInCategory.OST_PipeCurves,DB.BuiltInCategory.OST_FlexPipeCurves))
    transforms={}
    for row in rows:
        rec=row['new']
        if not rec:continue
        parts=rec.get('fid','').split('|',2)
        if len(parts)!=3 or parts[0]!='sys' or int(parts[1]) not in codes:continue
        lid=row['_linkId']
        link=loaded.get(lid)
        if not link:continue
        if lid not in transforms:transforms[lid]=(link.GetLinkDocument(),link.GetTotalTransform())
        d,t=transforms[lid]
        if d is None:continue
        try:
            e=d.GetElement(row['uid'])
            p=e.get_Parameter(DB.BuiltInParameter.RBS_PIPE_OUTER_DIAMETER)
            if not p or p.AsDouble()<=0:p=e.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM)
            radius=p.AsDouble()*152.4
            if radius<=0:continue
            curve=e.Location.Curve
            points=[mm(t.OfPoint(q)) for q in curve.Tessellate()]
            if len(points)<2:continue
            lo,hi=bounds(points)
            result[(lid,e.UniqueId)]=([x-radius for x in lo],[x+radius for x in hi],points,radius)
        except Exception:continue
    return result
