# -*- coding: utf-8 -*-
from pyrevit.api import DB
from System.Collections.Generic import List
import math

MM = 1.0/304.8
TOL = MM
BIC = DB.BuiltInCategory
BAT = -2000077
LABELS = ['Grid chains','Overall grids','Internal dimensions','Panel tags','Insulation batting','Boundary lines']
def number(i):
    return i.Value if hasattr(i,'Value') else i.IntegerValue

def typename(t):
    p=t.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
    return (p.AsString() if p else None) or ''

def catalog(doc):
    dims={}
    tags={}
    for t in DB.FilteredElementCollector(doc).OfClass(DB.DimensionType):
        if t.StyleType==DB.DimensionStyleType.Linear and typename(t):
            dims[typename(t)]=t
    for cat,label in [(BIC.OST_AssemblyTags,'Assembly'),(BIC.OST_MultiCategoryTags,'Wall')]:
        for t in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol).OfCategory(cat):
            tags[u'{} | {} / {}'.format(label,t.FamilyName,typename(t))]=t
    lines={}
    root=doc.Settings.Categories.get_Item(BIC.OST_Lines)
    for c in root.SubCategories:
        if c.Name not in ['<Invisible lines>','<Sketch>','<Insulation Batting Lines>']:
            lines[c.Name]=c.GetGraphicsStyle(DB.GraphicsStyleType.Projection)
    return dims,tags,lines

def axis(d,axes):
    for i,a in enumerate(axes):
        if abs(a.DotProduct(d))>0.99999999:
            return i

def run(doc,v,cfg):
    axes=[v.RightDirection,v.UpDirection]
    floor=v.GenLevel.ProjectElevation
    def point(i,x,y):
        return axes[i]*x+axes[1-i]*y+DB.XYZ.BasisZ*floor
    def collect():
        return DB.FilteredElementCollector(doc,v.Id).WhereElementIsNotElementType()
    chosen=cfg['options']
    if cfg.get('reference'):cfg['shift']=shift_between(cfg['reference'],v)
    old=set()
    if any(chosen[16:]):
        for cls in (DB.IndependentTag,DB.Dimension):old.update(collect().OfClass(cls).ToElementIds())
    made=[0]*len(LABELS)
    skipped=[0]*len(LABELS)
    notes=[]
    def note(txt):
        if txt not in notes:notes.append(txt)
    def attempt(k,fn):
        if cfg.get("estimate"):
            made[k]+=1
            return True
        sub=DB.SubTransaction(doc)
        sub.Start()
        try:
            fn()
            if sub.Commit()!=DB.TransactionStatus.Committed:raise ValueError('Invalid reference')
            made[k]+=1
            return True
        except Exception as error:
            if sub.GetStatus()==DB.TransactionStatus.Started:sub.RollBack()
            note(LABELS[k]+u' - '+str(error)[:130])
            return False
    need_walls=any(chosen[2:6]) or chosen[7] or chosen[14] or (cfg.get('hiddenCuts') and any(chosen[11:13]))
    walls=[w for w in (collect().OfClass(DB.Wall) if need_walls else []) if w.Location and hasattr(w.Location,'Curve') and isinstance(w.Location.Curve,DB.Line)]
    def panel(w):
        return number(w.AssemblyInstanceId)>0 or 'precast' in w.Name.lower() or 'panel' in w.Name.lower()
    dims=[[],[]]
    if any(chosen[:3]):
        for z in collect().OfClass(DB.Dimension):
            if not isinstance(z.Curve,DB.Line) or not z.AreReferencesAvailable:continue
            i=axis(z.Curve.Direction,axes)
            if i is None:continue
            segs=list(z.Segments) if z.NumberOfSegments else [z]
            coords=set()
            for s in segs:
                if s.Value is None:continue
                for sign in (-1,1):
                    coords.add(round((s.Origin.DotProduct(axes[i])+sign*s.Value/2)/MM,1))
            if coords:
                isgrid=all(isinstance(doc.GetElement(r.ElementId),DB.Grid) for r in z.References)
                dims[i].append((sorted(coords),segs[0].Origin.DotProduct(axes[1-i]),isgrid))
    def dimension(k,i,pos,pts):
        coords=[round(x/MM,1) for x,r in pts]
        def create():
            arr=DB.ReferenceArray()
            for x,r in pts:arr.Append(r)
            p=point(i,pts[0][0],pos)
            z=doc.Create.NewDimension(v,DB.Line.CreateBound(p,p+axes[i]),arr,cfg['style'])
            doc.Regenerate()
            segs=list(z.Segments) if z.NumberOfSegments else [z]
            expected=sorted(b-a for a,b in zip(coords,coords[1:]))
            got=sorted(s.Value/MM for s in segs if s.Value is not None)
            if (not z.AreReferencesAvailable or z.get_BoundingBox(v) is None or len(got)!=len(expected)
                    or any(abs(a-b)>.3 for a,b in zip(expected,got))):
                raise ValueError('Unresolved or mismatched dimension')
        if attempt(k,create):dims[i].append((coords,pos,k!=2))
    if any(chosen[:2]):
        grids=[[],[]]
        for g in collect().OfClass(DB.Grid):
            if not isinstance(g.Curve,DB.Line):continue
            j=axis(g.Curve.Direction,axes)
            if j is not None:grids[1-j].append((g.Curve.GetEndPoint(0).DotProduct(axes[1-j]),DB.Reference(g)))
        for i in (0,1):
            pts=[]
            for x,r in sorted(grids[i],key=lambda t:t[0]):
                if not pts or x-pts[-1][0]>TOL:pts.append((x,r))
            for idx,sign in enumerate((1,-1)):
                if not cfg['sides'][i*2+idx]:continue
                if len(pts)<2 or not grids[1-i]:
                    note('Grid dimensions require visible perpendicular grid sets.')
                    continue
                edge=max(sign*x for x,r in grids[1-i])
                for k in (0,1):
                    if not chosen[k]:continue
                    part=pts if k==0 else [pts[0],pts[-1]]
                    if any([isg and y*sign>=edge-TOL and len(xs)==len(part) and
                           all([abs(a-b[0]/MM)<1 for a,b in zip(xs,part)]) for xs,y,isg in dims[i]]):
                        skipped[k]+=1
                        continue
                    pos=edge+cfg['offset']+k*cfg['spacing']
                    for j in range(8):
                        if not any(isg and abs(sign*pos-y)<cfg['spacing']*.8 for xs,y,isg in dims[i]):break
                        pos+=cfg['spacing']
                    dimension(k,i,sign*pos,part)
    if chosen[2] or chosen[4] or chosen[5]:
        vr=v.GetViewRange()
        cut=DB.PlanViewPlane.CutPlane
        lvl=doc.GetElement(vr.GetLevelId(cut))
        height=(lvl.ProjectElevation if isinstance(lvl,DB.Level) else floor)+vr.GetOffset(cut)
    if chosen[2]:
        # Sweep along the view axes. Only opposing faces bounding a clear interval qualify.
        faces=[[],[]]
        for w in walls:
            if not isinstance(w,DB.Wall) or w.WallType.Kind!=DB.WallKind.Basic:continue
            bounds=w.get_BoundingBox(None)
            if not bounds or bounds.Max.Z<height-TOL or bounds.Min.Z>height+TOL:continue
            for side in [DB.ShellLayerType.Exterior,DB.ShellLayerType.Interior]:
                for r in DB.HostObjectUtils.GetSideFaces(w,side):
                    f=w.GetGeometryObjectFromReference(r)
                    if not isinstance(f,DB.PlanarFace):continue
                    i=axis(f.FaceNormal,axes)
                    if i is None:continue
                    a,b=sorted(w.Location.Curve.GetEndPoint(j).DotProduct(axes[1-i]) for j in (0,1))
                    faces[i].append((f.Origin.DotProduct(axes[i]),a,b,f.FaceNormal.DotProduct(axes[i]),r,w,f))
        for i in (0,1):
            fs=sorted(faces[i],key=lambda f:f[0])
            limits=sorted(set(x for f in fs for x in f[1:3]))
            cells={}
            for a,b in zip(limits,limits[1:]):
                if b-a<TOL:continue
                mid=(a+b)/2
                active=[f for f in fs if f[1]<mid<f[2]]
                for left,right in zip(active,active[1:]):
                    if left[3]<0 or right[3]>0 or right[0]-left[0]<cfg['minimum']:continue
                    if not (panel(left[5]) and panel(right[5])):continue
                    key=(round(left[0]/MM,1),round(right[0]/MM,1))
                    runs=cells.setdefault(key,[])
                    if runs and abs(runs[-1][1]-a)<TOL and runs[-1][2][5].Id==left[5].Id and runs[-1][3][5].Id==right[5].Id:
                        runs[-1][1]=b
                    else:runs.append([a,b,left,right])
            for key in sorted(cells):
                for a,b,left,right in sorted(cells[key],key=lambda t:t[0]-t[1]):
                    if b-a<max(750*MM,v.Scale*MM*12):continue
                    if any(not g and a-500*MM<=y<=b+500*MM and any(abs(x-key[0])<1 for x in xs) and
                           any(abs(x-key[1])<1 for x in xs) for xs,y,g in dims[i]):
                        skipped[2]+=1
                        continue
                    inset=min(cfg['walloffset'],(b-a)*.46)
                    candidates=[a+inset,b-inset,(a+b)/2]
                    def free(y):
                        for f in (left,right):
                            q=point(i,f[0],y)
                            hit=f[6].Project(DB.XYZ(q.X,q.Y,height))
                            if hit is None or hit.Distance>TOL:return False
                        if any(abs(y-o)<v.Scale*6*MM and xs[0]<key[1]+100 and xs[-1]>key[0]-100 for xs,o,g in dims[i]):return False
                        for face in faces[1-i]:
                            if abs(face[0]-y)<v.Scale*4*MM and face[1]<right[0]-TOL and face[2]>left[0]+TOL:return False
                        return True
                    pos=next((y for y in candidates if free(y)),None)
                    if pos is None:
                        note('Some internal spans have no clear annotation space.')
                        continue
                    dimension(2,i,pos,[(left[0],left[4]),(right[0],right[4])])
    if chosen[3]:
        tagged=set()
        for t in collect().OfClass(DB.IndependentTag):
            if number(t.Category.Id) in (int(BIC.OST_MultiCategoryTags),int(BIC.OST_AssemblyTags),int(BIC.OST_WallTags)):
                tagged.update(t.GetTaggedLocalElementIds())
        sym=cfg['tag']
        assembly=number(sym.Category.Id)==int(BIC.OST_AssemblyTags)
        if not cfg.get('estimate') and not sym.IsActive:sym.Activate()
        tagged.update([w.AssemblyInstanceId for w in walls if w.Id in tagged and number(w.AssemblyInstanceId)>0])
        failed_panels={}
        comments={}
        for wall in walls:
            aid=wall.AssemblyInstanceId
            if number(aid)<0:continue
            param=wall.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
            value=(param.AsString() or '').strip() if param else ''
            if value:comments.setdefault(aid,set()).add(value)
        for aid,values in comments.items():
            if len(values)>1:
                note(u'{} has different wall comments: {}'.format(doc.GetElement(aid).AssemblyTypeName,', '.join(sorted(values))))
        for w in sorted(walls,key=lambda w:-w.Location.Curve.Length):
            if not panel(w):continue
            aid=w.AssemblyInstanceId
            if assembly and number(aid)<0:
                note('Some panels are not assembled. Choose a wall tag for these.')
                continue
            target=aid if assembly else w.Id
            if target in tagged or aid in tagged or w.Id in tagged:
                skipped[3]+=1
                continue
            c=w.Location.Curve
            orient=DB.TagOrientation.Horizontal if abs(c.Direction.DotProduct(axes[0]))>.7 else DB.TagOrientation.Vertical
            p=c.Evaluate(.5,True)+w.Orientation*(w.Width/2+cfg['tagoffset'])
            def tag():
                t=DB.IndependentTag.Create(doc,sym.Id,v.Id,DB.Reference(doc.GetElement(target)),False,orient,p)
                doc.Regenerate()
                if not t.TagText.strip(' ?') or t.get_BoundingBox(v) is None:raise ValueError('No tag value or hidden tag category')
            if cfg.get('estimate') and not assembly and 'COMMENT' in sym.FamilyName.upper():
                par=w.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
                if par and not (par.AsString() or '').strip():
                    skipped[3]+=1
                    note('Some wall Comments are blank. Check tag values before creating.')
                    continue
            if attempt(3,tag):
                tagged.add(target)
                if number(aid)>0:tagged.add(aid)
            elif number(aid)>0:failed_panels[aid]=doc.GetElement(aid).AssemblyTypeName
        for aid,name in failed_panels.items():
            if aid not in tagged:
                skipped[3]+=1
                note(u'No readable tag for {}. Check wall Comments, tag type and visibility.'.format(name))
    if chosen[4] or chosen[5]:
        draw_insulation(doc,v,cfg,walls,height,floor,chosen,collect,attempt,note,skipped)
    if cfg.get('estimate'):cfg['planned_dims']=dims
    if any(chosen[6:16]):advanced(doc,v,cfg,made,skipped,note,attempt,walls)
    if cfg.get('estimate') and any(chosen[16:]) and any(made):
        note('Spacing for new labels is checked during creation.')
    if any(chosen[16:]) and (not cfg.get('estimate') or cfg['existing']):adjust_labels(doc,v,cfg,old,attempt,skipped,note)
    return made,skipped,notes


def draw_insulation(doc,v,cfg,walls,height,floor,chosen,collect,attempt,note,skipped):
    from System.Collections.Generic import List
    options=DB.Options()
    options.DetailLevel=DB.ViewDetailLevel.Fine
    seed=None
    widths={}
    existing=[[],[]]
    for e in collect().OfClass(DB.CurveElement):
        if not isinstance(e,DB.DetailCurve) or not isinstance(e.GeometryCurve,DB.Line):continue
        if number(e.Category.Id)==BAT:
            line=e.GeometryCurve
            existing[0].append(line)
            param=e.LookupParameter('Insulation Width')
            if param:widths[line]=param.AsDouble()
            seed=e
        elif e.LineStyle and cfg['line'] and e.LineStyle.Id==cfg['line'].Id:
            existing[1].append(e.GeometryCurve)
    if chosen[4] and seed is None:
        seed=next((e for e in DB.FilteredElementCollector(doc).OfCategoryId(DB.ElementId(BAT)).OfClass(DB.CurveElement)
                   if isinstance(e,DB.DetailCurve) and isinstance(e.GeometryCurve,DB.Line) and isinstance(doc.GetElement(e.OwnerViewId),DB.ViewPlan)),None)
    if chosen[4] and seed is None:note('Draw one straight Revit insulation line in a plan as a sample, then retry batting.')
    def plot(k,p,q,width=0):
        p=DB.XYZ(p.X,p.Y,floor)
        q=DB.XYZ(q.X,q.Y,floor)
        if p.DistanceTo(q)<max(doc.Application.ShortCurveTolerance,2*MM):return
        ln=DB.Line.CreateBound(p,q)
        d=ln.Direction
        remaining=[(0.,ln.Length)]
        for prev in existing[k-4]:
            if abs(prev.Direction.DotProduct(d))<.999999:continue
            delta=prev.GetEndPoint(0)-p
            dist=delta.CrossProduct(d).GetLength()
            if dist>(max(TOL,width*.48) if k==4 else TOL):continue
            lo,hi=sorted((prev.GetEndPoint(j)-p).DotProduct(d) for j in (0,1))
            gaps=[]
            for a,b in remaining:
                if min(b,hi)-max(a,lo)<=TOL:
                    gaps.append((a,b))
                    continue
                if lo-a>TOL:gaps.append((a,lo))
                if b-hi>TOL:gaps.append((hi,b))
            remaining=gaps
            if not remaining:break
        if k==4 and remaining!=[(0.,ln.Length)]:
            # Keep designed end clearances and stepped pockets.
            remaining=[(a,b) for a,b in remaining if a>TOL and b<ln.Length-TOL]
        minimum=max(doc.Application.ShortCurveTolerance,MM*(10 if k==4 else 2))
        if not remaining:skipped[k]+=1
        for a,b in remaining:
            if b-a<minimum:
                skipped[k]+=1
                continue
            piece=DB.Line.CreateBound(p+d*a,p+d*b)
            def create():
                if k==5:
                    line=doc.Create.NewDetailCurve(v,piece)
                    line.LineStyle=cfg['line']
                else:
                    copied=DB.ElementTransformUtils.CopyElements(doc.GetElement(seed.OwnerViewId),List[DB.ElementId]([seed.Id]),v,DB.Transform.Identity,DB.CopyPasteOptions())
                    e=next(doc.GetElement(i) for i in copied if isinstance(doc.GetElement(i),DB.DetailCurve))
                    e.LookupParameter('Insulation Width').Set(width)
                    e.SetGeometryCurve(piece,True)
            if attempt(k,create):existing[k-4].append(piece)
    def insulated(mat):
        material=doc.GetElement(mat)
        return material and any(x in material.Name.lower() for x in ('insul','insua','inslu','insal','polystyrene','rockwool',' xps',' eps'))
    def spans(el,a,d,length):
        ray=DB.Line.CreateBound(a-d,a+d*(length+1))
        pieces=[]
        for s in el.get_Geometry(options):
            if not isinstance(s,DB.Solid) or s.Volume<1e-7:continue
            cuts=s.IntersectWithCurve(ray,DB.SolidCurveIntersectionOptions())
            for j in range(cuts.SegmentCount):
                seg=cuts.GetCurveSegment(j)
                pieces.append(sorted((seg.GetEndPoint(k)-a).DotProduct(d) for k in (0,1)))
        merged=[]
        for lo,hi in sorted(pieces):
            if merged and lo<merged[-1][1]+TOL:merged[-1][1]=max(merged[-1][1],hi)
            else:merged.append([lo,hi])
        return merged
    for w in walls:
        cs=w.WallType.GetCompoundStructure()
        if not cs:continue
        c=w.Location.Curve
        n=w.Orientation
        d=c.Direction
        base=c.GetEndPoint(0)
        outer=DB.HostObjectUtils.GetSideFaces(w,DB.ShellLayerType.Exterior) if w.WallType.Kind==DB.WallKind.Basic else []
        if not outer:continue
        face=w.GetGeometryObjectFromReference(outer[0])
        if not isinstance(face,DB.PlanarFace) or abs(face.FaceNormal.DotProduct(n))<.99999:continue
        origin=DB.XYZ(base.X,base.Y,height)+n*(face.Origin-base).DotProduct(n)
        depth=0
        for layer in cs.GetLayers():
            width=layer.Width
            mid=depth+width/2
            depth+=width
            if width<MM*5 or not (insulated(layer.MaterialId) or str(layer.Function)=='Insulation'):continue
            a=origin-n*mid
            parts=list(DB.PartUtils.GetAssociatedParts(doc,w.Id,False,True))
            targets=[w]
            if parts:
                targets=[]
                for pid in parts:
                    part=doc.GetElement(pid)
                    if any(insulated(mat) for mat in part.GetMaterialIds(False)):targets.append(part)
                if not targets:note('No identifiable insulation parts for wall '+str(w.Id))
            for target in targets:
                for lo,hi in spans(target,a,d,c.Length):
                    if hi-lo<10*MM:continue
                    p,q=a+d*lo,a+d*hi
                    # Preserve the actual outline at existing returns. Only
                    # draw side lines along the existing batting, never
                    # extend them across its concrete end clearances.
                    covered=[]
                    origin2d=DB.XYZ(p.X,p.Y,floor)
                    for prev in existing[0]:
                        if abs(prev.Direction.DotProduct(d))<.999999:continue
                        dist=(prev.GetEndPoint(0)-origin2d).CrossProduct(d).GetLength()
                        if dist>width*.48:continue
                        a0,a1=sorted((prev.GetEndPoint(j)-origin2d).DotProduct(d) for j in (0,1))
                        if min(hi-lo,a1)-max(0,a0)>TOL:covered.append((prev,dist))
                    if chosen[4] and seed:plot(4,p,q,width)
                    if chosen[5] and covered:
                        for prev,dist in covered:
                            if dist>TOL or abs(widths.get(prev,width)-width)>TOL:continue
                            for side in (-1,1):
                                h=n*(side*width/2)
                                plot(5,prev.GetEndPoint(0)+h,prev.GetEndPoint(1)+h)
                        continue
                    if chosen[5]:
                        h=n*(width/2)
                        plot(5,p+h,q+h)
                        plot(5,p-h,q-h)
                        plot(5,p-h,p+h)
                        plot(5,q-h,q+h)


LABELS.extend(['Floor SSL marks','Parapet elevations','Beam tags','Stair UP / DN','Landing SSL marks','Sections','Detail cuts','Plan callouts','Reference dimensions'])

def viewitems(d,u,cls):
    return DB.FilteredElementCollector(d,u.Id).OfClass(cls).WhereElementIsNotElementType()

def planitems(d,u,cat):
    return DB.FilteredElementCollector(d,u.Id).OfCategory(cat).WhereElementIsNotElementType()

def shift_between(source,target):
    def coordinates(u):
        coords={}
        for g in viewitems(u.Document,u,DB.Grid):
            if not isinstance(g.Curve,DB.Line):continue
            i=axis(g.Curve.Direction,[DB.XYZ.BasisX,DB.XYZ.BasisY])
            if i is not None:coords[g.Name]=(i,g.Curve.GetEndPoint(0).DotProduct([DB.XYZ.BasisY,DB.XYZ.BasisX][i]))
        return coords
    a,b=coordinates(source),coordinates(target)
    offsets=[[],[]]
    for key in set(a).intersection(b):
        j,x=a[key]
        if j!=b[key][0]:raise ValueError('Grid directions differ at '+key)
        offsets[1-j].append(b[key][1]-x)
    if any(len(row)<2 for row in offsets):
        raise ValueError('Need two matching horizontal and two vertical grids.')
    if any(max(row)-min(row)>TOL for row in offsets):
        raise ValueError('Grid positions differ by more than 1 mm. Check the reference plan.')
    if source.ViewDirection.Z<.9999:raise ValueError('Choose a downward-looking reference plan.')
    return DB.XYZ(offsets[0][0],offsets[1][0],target.GenLevel.ProjectElevation-source.GenLevel.ProjectElevation)

def is_tube(e):
    return (isinstance(e,DB.FamilyInstance) and e.Category and
            number(e.Category.Id)==int(BIC.OST_StructConnections) and
            'grout tube' in e.Symbol.FamilyName.lower().replace('_',' ') and
            isinstance(e.Location,DB.LocationPoint))

def tube_reference(t,source_ref,source):
    key=source_ref.ConvertToStableRepresentation(source).split(':')[-2]
    if key=='1':
        refs=t.GetReferences(DB.FamilyInstanceReferenceType.CenterLeftRight)
        return refs[0] if refs and len(refs)==1 else None
    if key not in ('31','45'):return None
    name=t.Symbol.FamilyName.lower()
    target='31' if 'straight' in name else '45' if 'slant' in name else None
    weak=t.GetReferences(DB.FamilyInstanceReferenceType.WeakReference) or []
    return next((r for r in weak if r.ConvertToStableRepresentation(t.Document).split(':')[-2]==target),None)

def match_tubes(doc,v,shift,source):
    visible=set(DB.FilteredElementCollector(doc,v.Id).WhereElementIsNotElementType().ToElementIds())
    tubes=[e for e in planitems(doc,v,BIC.OST_StructConnections) if is_tube(e)]
    index={}
    for t in tubes:
        p=t.Location.Point
        key=(int(round(p.X/MM/100)),int(round(p.Y/MM/100)))
        index.setdefault(key,[]).append(t)
    cache={}
    def match(e,tol):
        if e.Id in cache:return cache[e.Id]
        p=e.Location.Point+shift
        x,y=int(round(p.X/MM/100)),int(round(p.Y/MM/100))
        limit=min(tol,50)*MM+0.01*MM
        found=[]
        for i in range(x-1,x+2):
            for j in range(y-1,y+2):
                for t in index.get((i,j),[]):
                    if abs(t.HandOrientation.DotProduct(e.HandOrientation))<.99999:continue
                    if t.Location.Point.DistanceTo(p)<=limit:found.append(t)
        exact=[t for t in found if t.UniqueId==e.UniqueId]
        cache[e.Id]=exact[0] if exact else (found[0] if len(found)==1 else None)
        return cache[e.Id]
    def resolve(e,r,tol):
        if is_tube(e):
            t=match(e,tol)
            return tube_reference(t,r,source) if t else None
        if not isinstance(e,(DB.Wall,DB.FamilyInstance)):return None
        dst=doc.GetElement(e.UniqueId)
        if not dst or dst.Id not in visible or dst.Category.Id!=e.Category.Id:return None
        if isinstance(e,DB.FamilyInstance) and e.Symbol.FamilyName!=dst.Symbol.FamilyName:return None
        stable=r.ConvertToStableRepresentation(source)
        rr=DB.Reference.ParseFromStableRepresentation(doc,stable)
        return rr if rr.ElementId==dst.Id else None
    return tubes,resolve

def section_crosses(s,v,shift,limits):
    if s.IsCallout or s.ViewType not in (DB.ViewType.Section,DB.ViewType.Detail):return False
    b=s.CropBox
    if not b or not limits or abs(s.ViewDirection.Z)>.0001:return False
    tr=b.Transform
    a=tr.OfPoint(DB.XYZ(b.Min.X,b.Min.Y,b.Max.Z))+shift
    end=tr.OfPoint(b.Max)+shift
    z=v.GenLevel.ProjectElevation
    if min(a.Z,end.Z)>z+TOL or max(a.Z,end.Z)<z-TOL:return False
    left,bottom,right,top=limits
    lo,hi=0.,1.
    for p,q,u,w in [(a.X,end.X,left,right),(a.Y,end.Y,bottom,top)]:
        if abs(q-p)<TOL:
            if p<u or p>w:return False
        else:
            first,last=sorted(((u-p)/(q-p),(w-p)/(q-p)))
            lo=max(lo,first)
            hi=min(hi,last)
    return lo<=hi

def local_dowels(doc,v,style,estimate):
    unit = 1.0 / 304.8
    paper = unit * v.Scale
    axes = [v.RightDirection, v.UpDirection]
    level = v.GenLevel.ProjectElevation
    tol = 0.1 * unit
    def collect():
        return DB.FilteredElementCollector(doc, v.Id).WhereElementIsNotElementType()
    def xy(p):
        return [p.DotProduct(a) for a in axes]
    def point(i, x, y):
        return axes[i]*x + axes[1-i]*y + DB.XYZ.BasisZ*level
    def axis(n):
        for i, a in enumerate(axes):
            if abs(n.DotProduct(a)) > 0.99999999:
                return i
    def panel(t):
        return t.Host.Id if t.AssemblyInstanceId == DB.ElementId.InvalidElementId else t.AssemblyInstanceId
    def family(t):
        return t.Symbol.Family.Name.lower().replace('_',' ')
    tubes = {}
    panels = {}
    rows = [[], []]
    skipped = []
    for t in collect().OfCategory(DB.BuiltInCategory.OST_StructConnections):
        if not isinstance(t, DB.FamilyInstance) or 'grout tube' not in family(t):
            continue
        i = axis(t.HandOrientation)
        if i is None or not isinstance(t.Host, DB.Wall) or not isinstance(t.Location, DB.LocationPoint):
            skipped.append(str(t.Id))
            continue
        tubes[t.Id] = t
        panels.setdefault(panel(t), []).append(t)
        p = xy(t.Location.Point)
        rows[i].append((p[1-i], p[i], t))
    grids = [[], []]
    for g in collect().OfClass(DB.Grid):
        if not isinstance(g.Curve, DB.Line):
            continue
        j = axis(g.Curve.Direction)
        if j is None:
            continue
        curves = list(g.GetCurvesInView(DB.DatumExtentType.ViewSpecific, v)) or [g.Curve]
        ends = [xy(c.GetEndPoint(k)) for c in curves for k in (0,1)]
        edge = max(p[1] for p in ends) if j else min(p[0] for p in ends)
        grids[1-j].append((ends[0][1-j], g, edge))
    done, covered = set(), set()
    occupied = [[], []]
    for z in collect().OfClass(DB.Dimension):
        if z.OwnerViewId != v.Id or not isinstance(z.Curve, DB.Line):
            continue
        i = axis(z.Curve.Direction)
        if i is None:
            continue
        refs = list(z.References)
        ids = [r.ElementId for r in refs]
        for r in refs:
            t = tubes.get(r.ElementId)
            if t is None:
                continue
            if i == axis(t.HandOrientation):
                centers = t.GetReferences(DB.FamilyInstanceReferenceType.CenterLeftRight)
                if centers and any(c.ConvertToStableRepresentation(doc)==r.ConvertToStableRepresentation(doc) for c in centers):
                    covered.add(t.Id)
            elif len(ids)==2 and t.Host.Id in ids:
                done.add(panel(t))
        if z.AreReferencesAvailable and z.NumberOfSegments:
            segs = list(z.Segments)
            p = xy(segs[0].Origin)
            occupied[i].append((p[1-i], min(xy(s.Origin)[i]-s.Value/2 for s in segs),
                                 max(xy(s.Origin)[i]+s.Value/2 for s in segs)))
    counts = [0,0,0]
    def draw(kind, p, n, refs, lengths):
        if estimate:
            counts[kind]+=1
            return True
        sub = DB.SubTransaction(doc)
        sub.Start()
        try:
            ra = DB.ReferenceArray()
            for r in refs:
                ra.Append(r)
            line = DB.Line.CreateBound(p,p+n)
            z = doc.Create.NewDimension(v,line,ra,style)
            doc.Regenerate()
            segs = list(z.Segments) if z.NumberOfSegments else [z]
            if not z.AreReferencesAvailable or not z.get_BoundingBox(v) or any(s.Value is None or s.Value<=tol for s in segs):
                raise ValueError('invalid references')
            if lengths is not None:
                if len(segs)!=len(lengths) or any(abs(a-b)>tol for a,b in zip(sorted(lengths),sorted(s.Value for s in segs))):
                    raise ValueError('reference positions differ')
            if kind==1:
                if z.Value > lengths_limit + tol:
                    raise ValueError('outside panel')
                z.TextPosition = z.Origin+n*(z.Value/2+2.274*paper)-hand*(0.2*paper)
            elif kind==0:
                segs.sort(key=lambda s:s.Origin.DotProduct(n))
                for k,s in enumerate(segs):
                    if s.Value < 4.5*paper and (k==0 or k==len(segs)-1):
                        s.TextPosition = s.Origin+n*((-1 if k==0 else 1)*(s.Value/2+2.7*paper))
            if sub.Commit()!=DB.TransactionStatus.Committed:
                raise ValueError('could not commit')
            counts[kind]+=1
            return True
        except Exception as exc:
            if sub.GetStatus()==DB.TransactionStatus.Started:
                sub.RollBack()
            skipped.append(str(refs[0].ElementId)+' '+str(exc))
            return False

    def chain(kind,i,offset,pairs):
        return draw(kind,point(i,pairs[0][0],offset),axes[i],[r for x,r in pairs],
                    [b[0]-a[0] for a,b in zip(pairs,pairs[1:])])
    for i in (0,1):
        lines = []
        for x,g,edge in sorted(grids[i],key=lambda e:e[0]):
            if not lines or x-lines[-1][0]>tol:
                lines.append((x,g,edge))
        sign = 1 if i==0 else -1
        groups = []
        for entry in sorted(rows[i],key=lambda e:(e[0],e[1])):
            if not groups or entry[0]-groups[-1][0][0]>170*unit:
                groups.append([])
            groups[-1].append(entry)
        for group in groups:
            pts = []
            for y,x,t in sorted(group,key=lambda e:e[1]):
                if not pts or x-pts[-1][0]>tol:
                    pts.append((x,[]))
                pts[-1][1].append(t)
            pending = [(x,tt) for x,tt in pts if not any(t.Id in covered for t in tt)]
            if not pending:
                continue
            if not lines:
                skipped.append('No parallel grids for '+str(pending[0][1][0].Id))
                continue
            # Anchor each end to its nearest grid, keeping a single shared witness.
            anchor = {}
            pairs = []
            for x,tt in pending:
                near = min(lines,key=lambda q:abs(q[0]-x))
                if abs(near[0]-x)<=tol:
                    anchor[near[0]]=near[1]
                    continue
                cr = tt[0].GetReferences(DB.FamilyInstanceReferenceType.CenterLeftRight)
                if cr:
                    pairs.append((x,cr[0]))
                else:
                    skipped.append(str(tt[0].Id))
            if not pairs:
                continue
            for x,r in (pairs[0],pairs[-1]):
                q = min(lines,key=lambda e:abs(e[0]-x))
                anchor[q[0]]=q[1]
            pairs.extend((x,DB.Reference(g)) for x,g in anchor.items())
            pairs.sort(key=lambda e:e[0])
            lo,hi = pairs[0][0],pairs[-1][0]
            center = sum(y for y,x,t in group)/len(group)
            preferred = sign if center >= sum(e[0] for e in rows[i])/len(rows[i]) else -sign
            offsets = [center+j*paper*s for j in (8.7,12,16,20,24) for s in (preferred,-preferred)]
            def score(o):
                return (sum(1 for y,a,b in occupied[i] if abs(o-y)<7*paper and a<hi+3*paper and b>lo-3*paper),
                        sum(1 for y,x,t in rows[i] if abs(o-y)<5*paper and lo<=x<=hi))
            offset = min(offsets,key=score)
            if chain(0,i,offset,pairs):
                occupied[i].append((offset,lo,hi))

    if panels:
        for key,g in panels.items():
            if key in done:
                continue
            def rank(t):
                h=t.Host
                p=t.Location.Point+t.HandOrientation*(5.512*paper)
                c=h.Location.Curve
                dist=min(abs((p-c.GetEndPoint(j)).DotProduct(t.HandOrientation)) for j in [0,1])/unit
                gap=min(abs((p-u.Location.Point).DotProduct(t.HandOrientation))/unit for u in g if u.Host.Id==h.Id)
                row=sum(u.Host.Id==h.Id and abs((u.Location.Point-t.Location.Point).DotProduct(t.GetTransform().BasisZ))<0.001 for u in g)
                return (row,dist>180 and gap>120,sum(u.Host.Id==h.Id for u in g),'slant' in family(t),min(gap,260),min(dist,900))
            for t in sorted(g,key=rank,reverse=True):
                h=t.Host
                n=t.GetTransform().BasisZ
                hand=t.HandOrientation
                if abs(n.DotProduct(h.Orientation))<0.999999 or not family(t).startswith('ncp-grout tube'):
                    continue
                k='31' if 'straight' in family(t) else '45' if 'slant' in family(t) else None
                weak=t.GetReferences(DB.FamilyInstanceReferenceType.WeakReference) or []
                ref=next((r for r in weak if r.ConvertToStableRepresentation(doc).split(':')[-2]==k),None)
                if not ref:
                    continue
                side=DB.ShellLayerType.Exterior if n.DotProduct(h.Orientation)>0 else DB.ShellLayerType.Interior
                faces=DB.HostObjectUtils.GetSideFaces(h,side)
                if not faces:
                    continue
                face=max(faces,key=lambda r:h.GetGeometryObjectFromReference(r).Area)
                p=t.Location.Point+hand*(5.512*paper)
                lengths_limit=h.Width
                if draw(1,DB.XYZ(p.X,p.Y,level),n,[face,ref],None):
                    break
            else:
                skipped.append('Panel '+str(key))
    return counts, skipped

def advanced(doc,v,cfg,made,skipped,note,attempt,walls):
    flags=cfg['options']
    ref=cfg.get('reference')
    source=ref.Document if ref else None
    shift=cfg['shift'] if ref else DB.XYZ.Zero
    if ref:
        note('Grid match   X {:+.0f}   Y {:+.0f}   Z {:+.0f} mm'.format(shift.X/MM,shift.Y/MM,shift.Z/MM))
    if any(flags[11:16]) and not ref:raise ValueError('Choose a reference project and plan.')
    floor=v.GenLevel.ProjectElevation
    def plane(p):return DB.XYZ(p.X,p.Y,floor)
    def near(p,q,mm):return plane(p).DistanceTo(plane(q))<=mm*MM
    def setparam(e,key,val):
        p=e.LookupParameter(key)
        if p and not p.IsReadOnly:p.Set(val)
    def centre(e):
        b=e.get_BoundingBox(None)
        return (b.Min+b.Max)*.5
    def inside(p,b,margin=0):
        return b.Min.X-margin<=p.X<=b.Max.X+margin and b.Min.Y-margin<=p.Y<=b.Max.Y+margin
    opt=DB.Options()
    opt.ComputeReferences=True
    opt.DetailLevel=DB.ViewDetailLevel.Fine
    def solids(el):
        for g in el.get_Geometry(opt):
            if isinstance(g,DB.Solid) and g.Volume>1e-8:yield g
            elif isinstance(g,DB.GeometryInstance):
                for s in g.GetInstanceGeometry():
                    if isinstance(s,DB.Solid) and s.Volume>1e-8:yield s
    def tops(el):
        return [f for solid in solids(el) for f in solid.Faces if isinstance(f,DB.PlanarFace) and f.FaceNormal.Z>.99999]
    match_marks=ref if cfg.get('usemarks',True) else None
    if flags[15]:copy_regions(doc,v,ref,shift,attempt,skipped,note)
    if flags[6] or flags[10]:
        sym=cfg.get('ssl')
        if not sym:raise ValueError('Load NCP_Filled Mark_DI for SSL marks.')
        if not cfg.get('estimate') and not sym.IsActive:sym.Activate()
        def marks(d,u):
            return [e.Location.Point for e in planitems(d,u,BIC.OST_GenericAnnotation)
                    if isinstance(e,DB.FamilyInstance) and isinstance(e.Location,DB.LocationPoint) and e.LookupParameter('LEVEL NAME') and e.LookupParameter('Elevation')]
        existing=marks(doc,v)
        samples=[p+shift for p in marks(source,ref)] if match_marks else []
        def label(k,p,z):
            if any(near(pt,p,500) for pt in existing):
                skipped[k]+=1
                return
            def place():
                e=doc.Create.NewFamilyInstance(plane(p),sym,v)
                for key,value in [('Elevation','{:+.3f}'.format(z*.3048)),('LEVEL NAME','S.S.L')]:
                    par=e.LookupParameter(key)
                    if not par or par.StorageType!=DB.StorageType.String or not par.Set(value):raise ValueError('Missing text field '+key)
            if attempt(k,place):existing.append(p)
        note('SSL labels are static. Verify them after changing levels.')
    if flags[6]:
        # A wall layout can hide floor categories. Only accept an actual top face near the plan level.
        bounds=[w.get_BoundingBox(None) for w in walls if w.get_BoundingBox(None)]
        def inplan(p):
            if v.CropBoxActive:
                b=v.CropBox
                return inside(b.Transform.Inverse.OfPoint(p),b)
            return bounds and min(b.Min.X for b in bounds)<=p.X<=max(b.Max.X for b in bounds) and min(b.Min.Y for b in bounds)<=p.Y<=max(b.Max.Y for b in bounds)
        floors=[]
        for fl in DB.FilteredElementCollector(doc).OfClass(DB.Floor).WhereElementIsNotElementType():
            b=fl.get_BoundingBox(None)
            if not b or abs(b.Max.Z-floor)>cfg['band']:continue
            if match_marks and not any(inside(p,b) for p in samples):continue
            if not match_marks and not inplan(centre(fl)):continue
            faces=[f for f in tops(fl) if abs(f.Origin.Z-floor)<=cfg['band']]
            if faces:floors.append((fl,b,faces))
        def above(p,f):
            hit=f.Project(DB.XYZ(p.X,p.Y,f.Origin.Z))
            return hit is not None and hit.Distance<TOL
        if match_marks:
            for p in samples:
                zs=[f.Origin.Z for fl,b,fs in floors if inside(p,b) for f in fs if above(p,f)]
                if zs and inplan(p):label(6,p,max(zs))
                else:skipped[6]+=1
        else:
            for fl,b,fs in floors:
                if any(inside(p,b) and any(above(p,f) for f in fs) for p in existing):
                    skipped[6]+=1
                    continue
                f=max(fs,key=lambda x:x.Area)
                pts=[DB.XYZ(b.Min.X+(b.Max.X-b.Min.X)*x,b.Min.Y+(b.Max.Y-b.Min.Y)*y,f.Origin.Z)
                     for x in (.5,.25,.75) for y in (.5,.25,.75)]
                p=next((q for q in pts if above(q,f) and inplan(q)),None)
                if p is not None:label(6,p,f.Origin.Z)
                else:skipped[6]+=1
        if not floors:note('No flat floor tops in the selected SSL range.')
    if flags[7]:
        style=cfg['spot']
        def spots(d,u):
            return [s for s in viewitems(d,u,DB.SpotDimension) if s.References.Size and s.get_BoundingBox(u)]
        covered=set(r.ElementId for s in spots(doc,v) for r in s.References)
        candidates=[w for w in walls if any(t in w.Name.lower() for t in ('prapet','parapet','parap'))]
        source_spots=spots(source,ref) if match_marks else []
        for w in candidates:
            c=w.Location.Curve
            if c.Length<400*MM:continue
            if w.Id in covered:
                skipped[7]+=1
                continue
            matched=None
            if ref:
                for s in source_spots:
                    p=s.Origin+shift
                    if c.Distance(DB.XYZ(p.X,p.Y,c.GetEndPoint(0).Z))<=w.Width/2+50*MM:
                        matched=s
                        break
            def spot():
                fs=tops(w)
                if not fs:raise ValueError('No horizontal parapet face')
                f=max(fs,key=lambda x:(x.Origin.Z,x.Area))
                test=[c.Evaluate(x,True) for x in (.5,.25,.75)]
                if matched:test.insert(0,c.Project(matched.Origin+shift).XYZPoint)
                p=next((DB.XYZ(x.X,x.Y,f.Origin.Z) for x in test if f.Project(DB.XYZ(x.X,x.Y,f.Origin.Z))),None)
                if p is None:raise ValueError('No clear spot position')
                bend=p+w.Orientation*cfg['leader']
                end=bend+v.RightDirection*(15*MM*v.Scale)
                if matched and matched.HasLeader:
                    bend=p+matched.LeaderShoulderPosition-matched.Origin
                    end=p+matched.LeaderEndPosition-matched.Origin
                z=doc.Create.NewSpotElevation(v,f.Reference,p,bend,end,p,True)
                z.ChangeTypeId(style.Id)
                setparam(z,'Single/Upper Value Prefix','T.O.P')
                doc.Regenerate()
                if not z.get_BoundingBox(v) or not z.References.Size:raise ValueError('Spot not visible')
            attempt(7,spot)
        if not candidates:note('No walls named Parapet or Prapet in this view.')
    if flags[8]:
        tag=cfg['beam']
        if not cfg.get('estimate') and not tag.IsActive:tag.Activate()
        covered=set(i for t in viewitems(doc,v,DB.IndependentTag) for i in t.GetTaggedLocalElementIds())
        for e in planitems(doc,v,BIC.OST_StructuralFraming):
            if not isinstance(e,DB.FamilyInstance) or str(e.StructuralType)!='Beam':continue
            if e.Id in covered or e.AssemblyInstanceId in covered:
                skipped[8]+=1
                continue
            def beam():
                curve=e.Location.Curve
                p=curve.Evaluate(.5,True)
                along=(curve.GetEndPoint(1)-curve.GetEndPoint(0)).Normalize()
                vertical=abs(along.DotProduct(v.UpDirection))>.7
                n=v.RightDirection if vertical else v.UpDirection
                orientation=DB.TagOrientation.Vertical if vertical else DB.TagOrientation.Horizontal
                t=DB.IndependentTag.Create(doc,tag.Id,v.Id,DB.Reference(e),False,orientation,plane(p)+n*cfg['beamoffset'])
                doc.Regenerate()
                if not t.TagText.strip(' ?') or not t.get_BoundingBox(v):raise ValueError('Tag is blank or hidden. Choose a different beam tag.')
            attempt(8,beam)
    if flags[9] or flags[10]:
        stairs=list(planitems(doc,v,BIC.OST_Stairs))
        notes=[e for e in viewitems(doc,v,DB.TextNote) if e.Text.strip().upper() in ('UP','DN','DOWN')]
        textid=doc.GetDefaultElementTypeId(DB.ElementTypeGroup.TextNoteType)
        profiles=[]
        for st in stairs:
            members=[st]
            if hasattr(st,'GetStairsRuns'):
                members=[doc.GetElement(i) for i in list(st.GetStairsRuns())+list(st.GetStairsLandings())]
            for member in members:
                faces=tops(member)
                if not faces:continue
                def midface(face):
                    b=face.GetBoundingBox()
                    return face.Evaluate(DB.UV((b.Min.U+b.Max.U)/2,(b.Min.V+b.Max.V)/2))
                profiles.append((member,faces,midface))
        for member,fs,midface in profiles:
            if flags[9] and len(fs)>=3:
                zmax=max(f.Origin.Z for f in fs)
                zmin=min(f.Origin.Z for f in fs)
                if zmax-zmin<250*MM:continue
                upward=abs(floor-zmin)<abs(floor-zmax)
                # A flight terminating at a shared intermediate landing is the lower flight.
                if any(abs(zmax-min(x.Origin.Z for x in other))<450*MM and max(x.Origin.Z for x in other)>zmax+500*MM and
                       plane(centre(member)).DistanceTo(plane(centre(el)))<3000*MM for el,other,fn in profiles):upward=True
                elif any(abs(zmin-max(x.Origin.Z for x in other))<450*MM and min(x.Origin.Z for x in other)<zmin-500*MM and
                         plane(centre(member)).DistanceTo(plane(centre(el)))<3000*MM for el,other,fn in profiles):upward=False
                text='UP' if upward else 'DN'
                b=member.get_BoundingBox(None)
                if any(inside(n.Coord,b,500*MM) and n.Text.strip().upper() in ([text,'DOWN'] if text=='DN' else [text]) for n in notes):
                    skipped[9]+=1
                else:
                    p=midface(max(fs,key=lambda f:f.Origin.Z*(-1 if upward else 1)))
                    def stair():
                        n=DB.TextNote.Create(doc,v.Id,plane(p),text,textid)
                        notes.append(n)
                    attempt(9,stair)
            if flags[10]:
                landings=[f for f in fs if f.Area>8 and f.Origin.Z>floor-2700*MM and f.Origin.Z<floor+2700*MM and abs(f.Origin.Z-floor)>300*MM]
                if not landings:continue
                f=max(landings,key=lambda x:x.Area)
                pt=midface(f)
                if match_marks:
                    b=member.get_BoundingBox(None)
                    for p in samples:
                        if inside(p,b) and near(p,pt,1700):label(10,p,f.Origin.Z)
                else:label(10,pt,f.Origin.Z)
        if not profiles:note('No visible stair geometry.')
    if any(flags[11:14]):match_sections(doc,v,cfg,made,skipped,note,attempt,walls,ref,source,shift,floor,flags,near,setparam)
    if flags[14]:match_dimensions(doc,v,cfg,made,skipped,note,attempt,walls,ref,source,shift,floor)

def match_sections(doc,v,cfg,made,skipped,note,attempt,walls,ref,source,shift,floor,flags,near,setparam):
    names=set(e.Name for e in planitems(source,ref,BIC.OST_Viewers))
    limits=None
    if cfg.get('hiddenCuts'):
        boxes=[w.get_BoundingBox(None) for w in walls]
        boxes=[b for b in boxes if b]
        if boxes:
            margin=500*MM
            limits=(min(b.Min.X for b in boxes)-margin,min(b.Min.Y for b in boxes)-margin,
                    max(b.Max.X for b in boxes)+margin,max(b.Max.Y for b in boxes)+margin)
        note('Hidden cuts are matched by floor elevation and wall extents. Check their locations.')
    elif ref.GetCategoryHidden(DB.ElementId(BIC.OST_Sections)):
        note('Sections are hidden in the reference. Enable Include hidden cuts on Reference.')
    available=[s for s in DB.FilteredElementCollector(source).OfClass(DB.ViewSection)
               if not s.IsTemplate and s.ViewType in (DB.ViewType.Section,DB.ViewType.Detail) and (s.Name in names or (limits and section_crosses(s,v,shift,limits)))]
    views=[e for e in DB.FilteredElementCollector(doc).OfClass(DB.View)]
    templates={e.Name:e for e in views if e.IsTemplate}
    used=set(e.Name.lower() for e in views)
    local=[e for e in views if isinstance(e,DB.ViewSection) and not e.IsTemplate]
    types=[e for e in DB.FilteredElementCollector(doc).OfClass(DB.ViewFamilyType)]
    def centrebox(b):
        return b.Transform.OfPoint((b.Min+b.Max)*.5)
    def aligned(s,e):
        if s.ViewType!=e.ViewType or s.IsCallout!=e.IsCallout:return False
        if e.IsCallout and e.GetCalloutParentId()!=v.Id:return False
        if not s.ViewDirection.IsAlmostEqualTo(e.ViewDirection):return False
        a,b=s.CropBox,e.CropBox
        if not a or not b:return False
        if abs((a.Max.X-a.Min.X)-(b.Max.X-b.Min.X))>TOL or abs((a.Max.Y-a.Min.Y)-(b.Max.Y-b.Min.Y))>TOL:return False
        if s.IsCallout:return near(centrebox(a)+shift,centrebox(b),1)
        return (a.Transform.OfPoint(a.Max)+shift).DistanceTo(b.Transform.OfPoint(b.Max))<=TOL
    added=[]
    for s in available:
        k=13 if s.IsCallout else 11 if s.ViewType==DB.ViewType.Section else 12
        if not flags[k]:continue
        if s.IsCallout and s.GetCalloutParentId()!=ref.Id:
            skipped[k]+=1
            continue
        vf=source.GetElement(s.GetTypeId())
        target=next((t for t in types if t.ViewFamily==vf.ViewFamily and typename(t)==typename(vf)),None)
        if target is None or not s.CropBoxActive or s.GetCropRegionShapeManager().ShapeSet or s.GetCropRegionShapeManager().NumberOfSplitRegions>1:
            skipped[k]+=1
            note('Review view type or crop for '+s.Name)
            continue
        if any(aligned(s,e) or (s.IsCallout and e.IsCallout and e.GetCalloutParentId()==v.Id and
                (e.Name==s.Name or near(centrebox(s.CropBox)+shift,centrebox(e.CropBox),150))) for e in local):
            skipped[k]+=1
            continue
        name=cfg['prefix']+s.Name
        if name.lower() in used:
            root=name
            index=2
            while name.lower() in used:
                name=root+' ('+str(index)+')'
                index+=1
            note('Different cut already uses '+root+'. New name: '+name)
        def createview():
            b=s.CropBox
            t=b.Transform
            if s.IsCallout:
                if abs(s.ViewDirection.Z)<.999:raise ValueError('Only plan callouts supported')
                e=DB.ViewSection.CreateCallout(doc,v.Id,target.Id,t.OfPoint(b.Min)+shift,t.OfPoint(b.Max)+shift)
            else:
                tr=DB.Transform.Identity
                tr.Origin=t.Origin+shift
                tr.BasisX=t.BasisX.Negate()
                tr.BasisY=t.BasisY
                tr.BasisZ=t.BasisZ.Negate()
                box=DB.BoundingBoxXYZ()
                box.Transform=tr
                box.Min=DB.XYZ(-b.Max.X,b.Min.Y,-b.Max.Z)
                box.Max=DB.XYZ(-b.Min.X,b.Max.Y,-b.Min.Z)
                factory=DB.ViewSection.CreateSection if k==11 else DB.ViewSection.CreateDetail
                e=factory(doc,target.Id,box)
            e.ViewTemplateId=DB.ElementId.InvalidElementId
            e.Name=name
            temp=source.GetElement(s.ViewTemplateId)
            if temp and temp.Name in templates:e.ApplyViewTemplateParameters(templates[temp.Name])
            elif temp:note('No matching template for '+name)
            e.Scale=s.Scale
            e.DetailLevel=s.DetailLevel
            e.Discipline=s.Discipline
            e.DisplayStyle=s.DisplayStyle
            e.PartsVisibility=s.PartsVisibility
            e.CropBoxVisible=s.CropBoxVisible
            if k==13:setparam(e,'Far Clip Settings',0)
            for key in ('Far Clipping','Annotation Crop','Hide at scales coarser than'):
                p=s.LookupParameter(key)
                if p and p.StorageType==DB.StorageType.Integer:setparam(e,key,p.AsInteger())
            if k==13:setparam(e,'Far Clip Offset',b.Max.Z-b.Min.Z)
            p=s.LookupParameter('Title on Sheet')
            if p and p.AsString():setparam(e,'Title on Sheet',p.AsString())
            doc.Regenerate()
            if not aligned(s,e):raise ValueError('Crop or direction differs from reference')
            added.append(e.Name)
        if attempt(k,createview):
            used.add(name.lower())
            if cfg.get('estimate'):note('New cut: '+name)
    if added:
        visible=set(e.Name for e in planitems(doc,v,BIC.OST_Viewers))
        missing=[name for name in added if name not in visible]
        if missing:note('{} new markers hidden by view settings. Check unused sections and scale.'.format(len(missing)))
        note('New views are unplaced. Check the model cut before adding them to sheets.')
    if not available:note('No visible section or detail markers in the reference plan.')

def match_dimensions(doc,v,cfg,made,skipped,note,attempt,walls,ref,source,shift,floor):
    axes=[v.RightDirection,v.UpDirection]
    def spec(e):
        if not e.AreReferencesAvailable or not isinstance(e.Curve,DB.Line):return None
        i=axis(e.Curve.Direction,axes)
        if i is None:return None
        segs=list(e.Segments) if e.NumberOfSegments else [e]
        if any(seg.Value is None for seg in segs):return None
        delta=shift if e.Document.Equals(source) else DB.XYZ.Zero
        coords=sorted(set(round(((seg.Origin+delta).DotProduct(axes[i])+sign*seg.Value*.5)/MM,1)
                          for seg in segs for sign in (-1,1)))
        return i,coords,(segs[0].Origin+delta).DotProduct(axes[1-i])
    grids={e.Name:e for e in viewitems(doc,v,DB.Grid)}
    present=[spec(e) for e in viewitems(doc,v,DB.Dimension) if e.OwnerViewId==v.Id and not isinstance(e,DB.SpotDimension)]
    for i,rows in enumerate(cfg.get('planned_dims',[])):
        present.extend((i,xs,y) for xs,y,g in rows)
    candidates=[[],[]]
    unsupported=0
    tube_total=0
    tube_missing=0
    tubes=None
    resolve=None
    def index_faces():
        for w in walls:
            if w.WallType.Kind!=DB.WallKind.Basic:continue
            for side in [DB.ShellLayerType.Exterior,DB.ShellLayerType.Interior]:
                for r in DB.HostObjectUtils.GetSideFaces(w,side):
                    f=w.GetGeometryObjectFromReference(r)
                    if not isinstance(f,DB.PlanarFace):continue
                    j=axis(f.FaceNormal,axes)
                    if j is None:continue
                    a,b=sorted(w.Location.Curve.GetEndPoint(k).DotProduct(axes[1-j]) for k in (0,1))
                    candidates[j].append((f.Origin.DotProduct(axes[j])/MM,a,b,r))
    indexed=False
    for s in viewitems(source,ref,DB.Dimension):
        if s.OwnerViewId!=ref.Id or isinstance(s,DB.SpotDimension):continue
        refs=list(s.References)
        items=[source.GetElement(r.ElementId) for r in refs]
        mixed=any(is_tube(e) for e in items)
        if mixed:
            tube_total+=1
            if tubes is None:tubes,resolve=match_tubes(doc,v,shift,source)
            if not tubes:
                tube_missing+=1
                skipped[14]+=1
                continue
        elif not items or not all(isinstance(e,(DB.Grid,DB.Wall)) for e in items):
            skipped[14]+=1
            unsupported+=1
            continue
        data=spec(s)
        if not data:
            skipped[14]+=1
            continue
        i,xs,y=data
        grid=all(isinstance(e,DB.Grid) for e in items)
        def exists(coords):
            return any(z and z[0]==i and (grid or abs(z[2]-y)<3000*MM)
                       and any(all(abs(x-a)<1 for x,a in zip(z[1][j:],coords))
                               for j in range(len(z[1])-len(coords)+1)) for z in present)
        if exists(xs):
            skipped[14]+=1
            continue
        pairs=[]
        if mixed:
            try:
                for e,r in zip(items,refs):
                    if isinstance(e,DB.Grid):
                        dest=DB.Reference(grids[e.Name]) if e.Name in grids else None
                    else:dest=resolve(e,r,cfg['tolerance'])
                    if not dest:break
                    pairs.append((None,dest))
            except Exception:
                pairs=[]
            if len(pairs)!=len(items) or len(pairs)!=len(xs):
                tube_missing+=1
                skipped[14]+=1
                continue
        elif grid and all(e.Name in grids for e in items):
            pairs=sorted([(grids[e.Name].Curve.GetEndPoint(0).DotProduct(axes[i])/MM,DB.Reference(grids[e.Name])) for e in items],key=lambda p:p[0])
        elif all(isinstance(e,DB.Wall) for e in items):
            if not indexed:
                index_faces()
                indexed=True
            for x in xs:
                valid=[c for c in candidates[i] if abs(c[0]-x)<=cfg['tolerance'] and c[1]-TOL<=y<=c[2]+TOL]
                if not valid:break
                c=min(valid,key=lambda a:abs(a[0]-x))
                pairs.append((c[0],c[3]))
        if len(pairs)!=len(xs) or len(pairs)<2:
            skipped[14]+=1
            note('Skipped unsupported references or unmatched walls. Only grid and wall-face chains are matched.')
            continue
        coords=xs if mixed else [x for x,r in pairs]
        if exists(coords):
            skipped[14]+=1
            continue
        if any(z and z[0]==i and abs(z[2]-y)<6*v.Scale*MM and
               min(z[1][-1],coords[-1])-max(z[1][0],coords[0])>1 for z in present):
            skipped[14]+=1
            note('Reference dimension {} skipped to avoid an occupied dimension line.'.format(s.Id))
            continue
        def create_dim():
            p=axes[i]*(coords[0]*MM)+axes[1-i]*y+DB.XYZ.BasisZ*floor
            ra=DB.ReferenceArray()
            for x,r in pairs:ra.Append(r)
            z=doc.Create.NewDimension(v,DB.Line.CreateBound(p,p+axes[i]),ra,cfg['style'])
            doc.Regenerate()
            got=spec(z)
            tol=min(50,cfg['tolerance'])+.1 if mixed else 1
            if not got or not z.get_BoundingBox(v) or len(got[1])!=len(coords) or any(abs(a-b)>tol for a,b in zip(got[1],coords)):
                raise ValueError('Witness positions could not be verified')
            present.append(got)
        if attempt(14,create_dim) and cfg.get('estimate'):present.append((i,coords,y))
    if unsupported:note('{} other unsupported dimension strings skipped.'.format(unsupported))
    if tube_total:
        note('{} reference grout-tube strings. {} without complete local matches.'.format(tube_total,tube_missing))
        if not tubes:
            nearby=sum(1 for e in DB.FilteredElementCollector(doc).OfCategory(BIC.OST_StructConnections).WhereElementIsNotElementType()
                       if is_tube(e) and abs(e.Location.Point.Z-floor)<500*MM)
            note('No visible tubes. {} local tube origins within 500 mm of this level. Check placement and visibility. No tubes are copied.'.format(nearby))
    if cfg.get('localDowel'):
        if tubes is None:tubes=[e for e in planitems(doc,v,BIC.OST_StructConnections) if is_tube(e)]
        if tubes:
            if not cfg.get('estimate'):doc.Regenerate()
            counts,failures=local_dowels(doc,v,cfg['style'],cfg.get('estimate'))
            made[14]+=sum(counts)
            skipped[14]+=len(failures)
            note('Local dowel layout: {} grid strings, {} panel offsets.'.format(counts[0],counts[1]))
            if not cfg.get('estimate') and failures:
                failed=[msg for msg in failures if msg.startswith('Panel ')]
                if failed:note('No valid face offset: '+', '.join(failed[:10]))
            if cfg.get('estimate') and tube_total:note('Local candidates may overlap reference matches. Create rechecks coverage before adding local dimensions.')
        elif not tube_total:note('No visible local grout tubes for Dowel Dimensions.')


LABELS.extend(['Plan regions','Adjust tag heads','Adjust dim. text'])

def copy_regions(doc,v,ref,shift,attempt,skipped,note):
    # Use Revit's own view-to-view copy to retain the region sketch and local range.
    if abs(shift.Z)>TOL:
        raise ValueError('Plan regions require matching plan elevations. Select a matching storey.')
    def regions(u):
        return DB.FilteredElementCollector(u.Document).OwnedByView(u.Id).OfCategory(BIC.OST_PlanRegion)
    def outline(region,offset):
        ids=list(region.GetDependentElements(DB.ElementClassFilter(DB.Sketch)))
        if len(ids)!=1:raise ValueError('Plan region sketch unavailable. Review '+str(region.Id))
        sketch=region.Document.GetElement(ids[0])
        loops=[]
        for loop in sketch.Profile:
            points=[]
            for c in loop:
                for p in c.Tessellate():
                    p=p+offset
                    points.append((p.X/MM,p.Y/MM))
            if not points:raise ValueError('Plan region has no boundary.')
            loops.append(points)
        if not loops:raise ValueError('Empty region sketch.')
        return loops
    def rect(loop):
        x,y=zip(*loop)
        return min(x),min(y),max(x),max(y)
    def same(a,b):
        def matches(p,q):
            return len(p)==len(q) and all(any(abs(x-u)<=1 and abs(y-w)<=1 for u,w in q) for x,y in p)
        return len(a)==len(b) and all(any(matches(p,q) and matches(q,p) for q in b) for p in a)
    def intersects(a,b):
        for p in a:
            x,y,r,t=rect(p)
            for q in b:
                u,w,h,k=rect(q)
                if min(h,r)>=max(x,u)-1 and min(k,t)>=max(y,w)-1:return True
        return False
    current=[outline(r,DB.XYZ.Zero) for r in regions(v)]
    work=list(regions(ref))
    if not work:note('The reference plan has no plan regions.')
    for r in work:
        loops=outline(r,shift)
        if any(same(loops,q) for q in current):
            skipped[15]+=1
            continue
        if any(intersects(loops,q) for q in current):
            skipped[15]+=1
            note('Region {} skipped. Its boundary extents intersect an existing region.'.format(r.Id))
            continue
        def create():
            tr=DB.Transform.CreateTranslation(DB.XYZ(shift.X,shift.Y,0))
            ids=DB.ElementTransformUtils.CopyElements(ref,List[DB.ElementId]([r.Id]),v,tr,DB.CopyPasteOptions())
            doc.Regenerate()
            copied=[doc.GetElement(i) for i in ids if doc.GetElement(i).Category and doc.GetElement(i).Category.Id==r.Category.Id]
            if len(copied)!=1 or copied[0].OwnerViewId!=v.Id or not same(loops,outline(copied[0],DB.XYZ.Zero)):
                raise ValueError('Copied region failed boundary verification.')
        if attempt(15,create):current.append(loops)
    note('Check local view ranges in Revit. The API verifies boundaries only.')

def adjust_labels(doc,v,cfg,old,attempt,skipped,note):
    # Work in paper millimetres. Dimension line bounds include the witnesses,
    # so estimate the extent of the value text separately for each segment.
    if not cfg.get('estimate'):doc.Regenerate()
    unit=MM*v.Scale
    right,up=v.RightDirection,v.UpDirection
    def coords(p):return (p.DotProduct(right)/unit,p.DotProduct(up)/unit)
    def bounds(b):
        pts=[coords(DB.XYZ(x,y,z)) for x in (b.Min.X,b.Max.X) for y in (b.Min.Y,b.Max.Y) for z in (b.Min.Z,b.Max.Z)]
        x,y=zip(*pts)
        return min(x),min(y),max(x),max(y)
    def hits(a,b):
        gap=cfg['gap']
        return min(a[2],b[2])+gap>max(a[0],b[0]) and min(a[3],b[3])+gap>max(a[1],b[1])
    def add(r,x,y):return r[0]+x,r[1]+y,r[2]+x,r[3]+y
    locked=[]
    jobs=[]
    def track(e,k,obj,r,p,d):
        if not cfg['options'][k] or e.Pinned or number(e.GroupId)>0 or (not cfg['existing'] and e.Id in old):
            locked.append(r)
        else:jobs.append((number(e.Id),k,obj,r,p,d))
    for cls in [DB.TextNote,DB.IndependentTag,DB.Dimension]:
        for e in viewitems(doc,v,cls):
            if e.OwnerViewId!=v.Id:continue
            box=e.get_BoundingBox(v)
            if not box:continue
            if isinstance(e,DB.IndependentTag) and not e.HasLeader and not e.IsOrphaned:
                track(e,16,e,bounds(box),e.TagHeadPosition,1 if e.TagOrientation==DB.TagOrientation.Vertical else 0)
            elif isinstance(e,DB.Dimension) and not isinstance(e,DB.SpotDimension) and isinstance(e.Curve,DB.Line) and e.AreReferencesAvailable:
                i=axis(e.Curve.Direction,[right,up])
                if i is None:continue
                size=e.DimensionType.get_Parameter(DB.BuiltInParameter.TEXT_SIZE)
                h=max(2.5,size.AsDouble()/MM if size else 2.5)
                for seg in (list(e.Segments) if e.NumberOfSegments else [e]):
                    try:
                        p=seg.TextPosition
                        x,y=coords(p)
                        w=max(2,len(seg.ValueOverride or seg.ValueString or '0000'))*.32*h+.5
                        a,b=(w,h*.65) if i==0 else (h*.65,w)
                        rect=(x-a,y-b,x+a,y+b)
                        if e.IsLocked or not seg.IsTextPositionAdjustable():locked.append(rect)
                        else:track(e,17,seg,rect,p,i)
                    except Exception:
                        continue
            else:locked.append(bounds(box))
    for e in planitems(doc,v,BIC.OST_GenericAnnotation):
        b=e.get_BoundingBox(v)
        if b:locked.append(bounds(b))
    jobs.sort(key=lambda j:(j[1],j[0]))
    rectangles=locked+[j[3] for j in jobs]
    start=len(locked)
    limit=cfg['travel']
    def in_crop(p):
        if not v.CropBoxActive:return True
        b=v.CropBox
        q=b.Transform.Inverse.OfPoint(p)
        return b.Min.X<=q.X<=b.Max.X and b.Min.Y<=q.Y<=b.Max.Y
    unresolved=[]
    for j,(eid,k,obj,r,p,i) in enumerate(jobs):
        idx=start+j
        if not any(hits(r,b) for b in rectangles[:idx]):continue
        placed=False
        # Try both directions along the wall first, then offset the tag
        # perpendicular to it. Keep dimension text on its own string.
        steps=[n*.5 for n in range(1,int(limit*2)+1)]
        if not steps or steps[-1]<limit:steps.append(limit)
        for step in steps:
            offsets=[(step,0),(-step,0)]
            if k==16:offsets.extend([(0,step),(0,-step)])
            for a,b in offsets:
                dx,dy=(b,a) if i else (a,b)
                dest=p+right*(dx*unit)+up*(dy*unit)
                target=add(r,dx,dy)
                if not in_crop(dest) or any(hits(target,b) for n,b in enumerate(rectangles) if n!=idx):continue
                def move():
                    if k==16:obj.TagHeadPosition=dest
                    else:obj.TextPosition=dest
                    actual=obj.TagHeadPosition if k==16 else obj.TextPosition
                    if actual.DistanceTo(dest)>TOL:raise ValueError('Position could not be verified.')
                if attempt(k,move):
                    rectangles[idx]=target
                    placed=True
                break
            if placed:break
        if not placed:
            skipped[k]+=1
            unresolved.append(eid)
    if unresolved:note('{} label conflicts need review. Element IDs: {}'.format(len(unresolved),', '.join(str(n) for n in sorted(set(unresolved))[:15])))
    note('Spacing uses approximate text boxes. Leaders, grouped and pinned annotations stay fixed.')

def dialog(doc,v,path,owner):
    import clr
    clr.AddReference('PresentationFramework')
    from System.IO import File
    from System.Windows import SystemParameters
    from System.Windows.Interop import WindowInteropHelper
    from System.Windows.Markup import XamlReader
    with File.OpenRead(path) as stream:
        win=XamlReader.Load(stream)
    if owner:WindowInteropHelper(win).Owner=owner
    win.Height=min(win.Height,SystemParameters.WorkArea.Height-32)
    win.Width=min(win.Width,SystemParameters.WorkArea.Width-28)
    c=win.FindName
    c('viewName').Text=v.Name
    c('scale').Text=u'{}    /    1 : {}'.format(v.GenLevel.Name,v.Scale)
    state=[None]
    def nav(idx):
        for j in range(5):
            c('page'+str(j)).Visibility=Visibility.Visible if idx==j else Visibility.Collapsed
            c('nav'+str(j)).Style=win.FindResource('PrimaryButton' if j==idx else 'SecondaryButton')
    from System.Windows import Visibility
    def handler(index):
        def move(sender,event):nav(index)
        return move
    for j in range(5):
        btn=c('nav'+str(j))
        btn.Click+=handler(j)
    def clear(sender=None,args=None):
        c('selected').Text='{} options selected'.format(sum(1 for j in range(len(LABELS)) if c('opt'+str(j)).IsChecked))
        state[0]=None
        c('create').IsEnabled=False
        c('summary').Text='Preview to see new and skipped items.'
        c('notes').Text=''
        c('status').Text='Preview your selection before creating annotations.'
    def toggle(value):
        for i in range(6 if value else len(LABELS)):c('opt'+str(i)).IsChecked=value
        if not value:
            c('localDowel').IsChecked=False
            c('hiddenCuts').IsChecked=False
    c('all').Click+=lambda s,e:toggle(True)
    c('none').Click+=lambda s,e:toggle(False)
    c('btnClose').Click+=lambda s,e:win.Close()
    def drag(s,e):
        if not c('btnClose').IsMouseOver:
            win.DragMove()
    c('headerDragArea').MouseLeftButtonDown+=drag
    def escape(s,e):
        if str(e.Key)=='Escape':win.Close()
    win.KeyDown+=escape
    dims,tags,lines=catalog(doc)
    def fill(name,items,preferred):
        box=c(name)
        for item in sorted(items):box.Items.Add(item)
        if items:box.SelectedItem=next((p for p in preferred if p in items),sorted(items)[0])
        box.SelectionChanged+=clear
    fill('style',dims,[u'/── 2.5 OP_NCP(Decimal)',u'/── 2 OP_NCP(Decimal)'])
    fill('tag',tags,['Wall | MULTI-CATEGORY COMMENT TAG / MULTI-CATEGORY TAG - (DEFAULT)']+sorted(x for x in tags if x.startswith('Assembly')))
    fill('line',lines,['1_Solid_NCP','<Thin Lines>'])
    for prefix,count in [('side',4),('opt',len(LABELS))]:
        for i in range(count):
            box=c(prefix+str(i))
            box.Checked+=clear
            box.Unchecked+=clear
    beams=dict((u'Beam | {} / {}'.format(t.FamilyName,typename(t)),t) for t in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol).OfCategory(BIC.OST_StructuralFramingTags))
    beams.update(dict((k,t) for k,t in tags.items() if k.startswith('Wall')))
    fill('beam',beams,['Wall | MULTI-CATEGORY COMMENT TAG / MULTI-CATEGORY TAG - (DEFAULT)']+sorted(k for k in beams if k.startswith('Beam')))
    spots={typename(e):e for e in DB.FilteredElementCollector(doc).OfClass(DB.SpotDimensionType) if e.StyleType==DB.DimensionStyleType.SpotElevation and typename(e)}
    fill('spot',spots,['Target Filled Dot','Target Filled','Target (Project)'])
    ssl=next((t for t in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol).OfCategory(BIC.OST_GenericAnnotation) if typename(t)=='NCP_Filled Mark_DI'),None)
    projects={'Current model only':None}
    for other in doc.Application.Documents:
        if not other.IsLinked and not other.Equals(doc) and not other.IsFamilyDocument:
            projects[other.Title]=other
    fill('project',projects,['Current model only'])
    plans={}
    def select_project(sender,event):
        plans.clear()
        box=c('refview')
        box.Items.Clear()
        d=projects.get(c('project').SelectedItem)
        if d:
            for plan in DB.FilteredElementCollector(d).OfClass(DB.ViewPlan):
                if not plan.IsTemplate and plan.GenLevel and plan.ViewType in [DB.ViewType.FloorPlan,DB.ViewType.EngineeringPlan]:
                    plans[plan.Name]=plan
            for name in sorted(plans):box.Items.Add(name)
            import re
            def key(name):
                return re.sub(r'^\d+\s*[.\-)]\s*','',name.upper().replace('(WORKING)','').strip()).strip()
            matches=[name for name in plans if key(name)==key(v.Name)]
            if v.Name in plans:box.SelectedItem=v.Name
            elif len(matches)==1:box.SelectedItem=matches[0]
        clear()
    c('project').SelectionChanged+=select_project
    c('refview').SelectionChanged+=clear
    def reference_only(sender,event):
        toggle(False)
        for j in range(11,16):c('opt'+str(j)).IsChecked=True
        c('status').Text='Reference options only. Uncheck anything you do not need, then preview.'
    c('refOnly').Click+=reference_only
    def choose_dowels(sender,event):
        if c('localDowel').IsChecked:c('opt14').IsChecked=True
    c('localDowel').Checked+=choose_dowels
    for key in ('hiddenCuts','localDowel'):
        c(key).Checked+=clear
        c(key).Unchecked+=clear
    c('usemarks').Checked+=clear
    c('usemarks').Unchecked+=clear
    for key in ('band','leader','beamoffset','prefix','tolerance'):c(key).TextChanged+=clear
    clear()
    fields=['offset','spacing','walloffset','minimum','tagoffset']
    for name in fields:c(name).TextChanged+=clear

    import json
    from System.IO import FileInfo
    from Microsoft.Win32 import OpenFileDialog, SaveFileDialog
    check_keys=['opt'+str(i) for i in range(len(LABELS))]+['side'+str(i) for i in range(4)]+['existing','usemarks','hiddenCuts','localDowel']
    entry_keys=fields+['band','leader','beamoffset','prefix','tolerance','gap','travel']
    picker_keys=['style','tag','line','beam','spot','project','refview']
    def snapshot():
        return {'format':'BA.PanelLayout','version':1,
                'flags':{k:bool(c(k).IsChecked) for k in check_keys},
                'values':{k:c(k).Text for k in entry_keys},
                'types':{k:c(k).SelectedItem for k in picker_keys}}
    def apply_preset(data):
        if not isinstance(data,dict) or data.get('format')!='BA.PanelLayout' or data.get('version')!=1:
            raise ValueError('Choose a BA Panel Layout preset.')
        if isinstance(data.get('flags'),dict):
            for k in ('hiddenCuts','localDowel'):data['flags'].setdefault(k,False)
        for key,keys in [('flags',check_keys),('values',entry_keys),('types',picker_keys)]:
            section=data.get(key)
            if not isinstance(section,dict):raise ValueError('Incomplete layout preset.')
            for k in keys:
                if k not in section:raise ValueError('Missing preset option '+k)
                x=section[k]
                if key=='flags':
                    if not isinstance(x,bool):raise ValueError('Invalid check box in preset.')
                elif not (key=='types' and x is None) and (not isinstance(x,type(u'')) and not isinstance(x,str) or len(x)>512):
                    raise ValueError('Invalid preset setting '+k)
        for k in check_keys:c(k).IsChecked=data['flags'][k]
        for k in entry_keys:c(k).Text=data['values'][k]
        missing=[]
        for k in picker_keys:
            x=data['types'][k]
            combo=c(k)
            if x is not None and not combo.Items.Contains(x):
                missing.append(k)
                combo.SelectedIndex=-1
            else:combo.SelectedItem=x
        clear()
        return missing
    defaults=snapshot()
    def save_preset(sender,event):
        try:
            dlg=SaveFileDialog()
            dlg.Filter='Panel Layout (*.json)|*.json'
            dlg.FileName='Panel Layout.json'
            dlg.OverwritePrompt=True
            if dlg.ShowDialog(win):
                File.WriteAllText(dlg.FileName,json.dumps(snapshot(),ensure_ascii=True,sort_keys=True,indent=2))
                c('presetInfo').Text='Saved '+dlg.FileName
        except Exception as ex:c('presetInfo').Text='Could not save. '+str(ex)[:170]
    def load_preset(sender,event):
        try:
            dlg=OpenFileDialog()
            dlg.Filter='Panel Layout (*.json)|*.json'
            if dlg.ShowDialog(win):
                if FileInfo(dlg.FileName).Length>65536:raise ValueError('Preset exceeds 64 KB.')
                missing=apply_preset(json.loads(File.ReadAllText(dlg.FileName)))
                c('presetInfo').Text=('Select unavailable settings: '+', '.join(missing)) if missing else 'Loaded '+dlg.FileName
        except Exception as ex:c('presetInfo').Text='Could not load. '+str(ex)[:170]
    def reset(sender,event):
        apply_preset(defaults)
        c('presetInfo').Text='Default layout restored.'
    c('savePreset').Click+=save_preset
    c('loadPreset').Click+=load_preset
    c('resetPreset').Click+=reset
    c('existing').Checked+=clear
    c('existing').Unchecked+=clear
    c('gap').TextChanged+=clear
    c('travel').TextChanged+=clear

    def settings():
        flags=[bool(c('opt'+str(i)).IsChecked) for i in range(len(LABELS))]
        sides=[bool(c('side'+str(i)).IsChecked) for i in range(4)]
        if not any(flags):raise ValueError('Select at least one annotation.')
        if any(flags[:2]) and not any(sides):raise ValueError('Choose a grid side.')
        cfg=dict(options=flags,sides=sides,hiddenCuts=bool(c('hiddenCuts').IsChecked),localDowel=bool(c('localDowel').IsChecked))
        for name,items,required in [('style',dims,any(flags[:3]) or flags[14]),('beam',beams,flags[8]),('spot',spots,flags[7]),('line',lines,flags[5]),('tag',tags,flags[3])]:
            cfg[name]=items.get(c(name).SelectedItem)
            if required and not cfg[name]:raise ValueError('Choose a loaded '+name+' type.')
        for name,enabled in zip(fields,[any(flags[:2]),any(flags[:2]),flags[2],flags[2],flags[3]]):
            if enabled:
                try:value=float(c(name).Text.strip().replace(',','.'))
                except ValueError:value=-1
                if not 0<value<=100000:raise ValueError('Use positive offsets and spans in mm.')
                cfg[name]=value*MM
        cfg['ssl']=ssl
        cfg['prefix']=c('prefix').Text
        cfg['usemarks']=bool(c('usemarks').IsChecked)
        use_ref=any(flags[11:16]) or (cfg['usemarks'] and any(flags[6:8]+[flags[10]]))
        cfg['reference']=plans.get(c('refview').SelectedItem) if use_ref else None
        if use_ref and not cfg['reference']:raise ValueError('Choose the other open project and a reference plan.')
        for name,enabled in [('band',flags[6]),('leader',flags[7]),('beamoffset',flags[8]),('tolerance',flags[14])]:
            if not enabled:continue
            x=float(c(name).Text.strip().replace(',','.'))
            if not 0<=x<=(100 if name=='tolerance' else 10000):raise ValueError('Check '+name+' range. Wall matching supports 0 to 100 mm.')
            cfg[name]=x if name=='tolerance' else x*MM
        cfg['existing']=bool(c('existing').IsChecked)
        if any(flags[16:]):
            cfg['gap']=float(c('gap').Text.replace(',','.'))
            cfg['travel']=float(c('travel').Text.replace(',','.'))
            if not (0<=cfg['gap']<=10 and 1<=cfg['travel']<=30):
                raise ValueError('Use 0 to 10 mm clearance and 1 to 30 mm movement on paper.')
        return cfg
    def preview(s,e):
        from System.Diagnostics import Stopwatch
        from System.Windows.Input import Cursors
        clear()
        clock=Stopwatch.StartNew()
        c('preview').IsEnabled=False
        c('status').Text='Checking selected options...'
        win.Cursor=Cursors.Wait
        try:
            cfg=settings()
            made,skip,notes=run(doc,v,dict(cfg,estimate=True))
            if c('project').SelectedIndex>0 and not cfg['reference']:
                notes.insert(0,'Current model options only. Click Reference only to use the selected reference plan.')
            rows=['{:<21} {:>4} {:>5}'.format('Action','Plan','Skip')]
            for i,label in enumerate(LABELS):
                if cfg['options'][i]:rows.append('{:<21} {:>4} {:>5}'.format(label,made[i],skip[i]))
            c('summary').Text='\n'.join(rows)
            count=sum(made)
            if count:
                state[0]=(cfg,made)
                c('create').Content='CREATE'
                c('create').IsEnabled=True
                msg='{} candidates. Create validates them in Revit.'.format(count)
            else:
                msg='Nothing new to create. Review skipped items or change options.'
                notes.insert(0,'All selected items already exist, lack matching elements or are unsupported.')
            c('notes').Text=u'\n'.join(notes)
            c('status').Text='{:0.1f}s   {}'.format(clock.Elapsed.TotalSeconds,msg)
        except Exception as exc:
            clear()
            c('summary').Text='Preview could not finish.'
            c('notes').Text=unicode(exc)
            c('status').Text='Check the preview message and try again.'
        finally:
            c('preview').IsEnabled=True
            win.Cursor=None
            nav(4)
    c('preview').Click+=preview
    def accept(s,e):
        if state[0]:win.DialogResult=True
    c('create').Click+=accept
    return win,state

def execute(doc,v,cfg):
    if doc.ActiveView.Id!=v.Id:raise ValueError('Active plan changed. Reopen Panel Layout.')
    t=DB.Transaction(doc,'BA Tools - Panel Layout')
    t.Start()
    try:
        result=run(doc,v,cfg)
        if not sum(result[0]):t.RollBack()
        else:
            if t.Commit()!=DB.TransactionStatus.Committed:raise ValueError('Revit did not commit the annotations.')
        return result
    finally:
        if t.GetStatus()==DB.TransactionStatus.Started:t.RollBack()

def main():
    import os
    from pyrevit import revit,forms
    doc=revit.doc
    v=doc.ActiveView
    if not isinstance(v,DB.ViewPlan) or not v.GenLevel or v.ViewDirection.Z<0.999:
        forms.alert('Open a floor or structural plan looking down.',title='Panel Layout')
        return
    win,state=dialog(doc,v,os.path.join(os.path.dirname(__file__),'PanelLayout.xaml'),revit.uidoc.Application.MainWindowHandle)
    if win.ShowDialog() and state[0]:
        cfg,expected=state[0]
        try:
            made,skip,notes=execute(doc,v,cfg)
            if not sum(made):
                forms.alert(u'No valid changes. Nothing was saved.\n'+u'\n'.join(notes[:10]),title='Panel Layout')
                return
            if made!=expected:
                notes.insert(0,'Preview estimated {}. Revit applied {} after validation.'.format(sum(expected),sum(made)))
            forms.alert(u'Applied {} changes in {}.\n\n{}'.format(sum(made),v.Name,'\n'.join('{}   {}'.format(LABELS[i],n) for i,n in enumerate(made) if n))+u'\n'+u'\n'.join(notes[:8]),title='Panel Layout')
        except Exception as error:forms.alert(str(error),title='Panel Layout')

if __name__=='__main__':
    main()
