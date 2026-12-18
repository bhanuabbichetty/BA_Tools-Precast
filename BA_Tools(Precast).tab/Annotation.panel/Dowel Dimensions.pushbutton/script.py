# -*- coding: utf-8 -*-
from pyrevit.api import DB

def run(doc, choices, style, gridstyle):
    v = doc.ActiveView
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
    done, covered, gridsets = set(), set(), set()
    occupied = [[], []]
    for z in collect().OfClass(DB.Dimension):
        if z.OwnerViewId != v.Id or not isinstance(z.Curve, DB.Line):
            continue
        i = axis(z.Curve.Direction)
        if i is None:
            continue
        refs = list(z.References)
        ids = [r.ElementId for r in refs]
        if len(ids) >= 2 and all(isinstance(doc.GetElement(e), DB.Grid) for e in ids):
            gridsets.add(frozenset(ids))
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
        sub = DB.SubTransaction(doc)
        sub.Start()
        try:
            ra = DB.ReferenceArray()
            for r in refs:
                ra.Append(r)
            line = DB.Line.CreateBound(p,p+n)
            z = doc.Create.NewDimension(v,line,ra,gridstyle if kind==2 else style)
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
        if 2 in choices and len(lines)>=2:
            edge = min(e[2] for e in lines) if i==0 else max(e[2] for e in lines)
            for margin,part in [(16,lines),(8,[lines[0],lines[-1]])]:
                key = frozenset(g.Id for x,g,end in part)
                if key not in gridsets:
                    if chain(2,i,edge-sign*margin*paper,[(x,DB.Reference(g)) for x,g,end in part]):
                        gridsets.add(key)
        if 0 not in choices:
            continue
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

    if 1 in choices:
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

def main():
    from pyrevit import revit, forms
    doc = revit.doc
    v = doc.ActiveView
    title = 'Dowel Dimensions'
    if not isinstance(v, DB.ViewPlan) or v.GenLevel is None or v.ViewDirection.Z < 0.99999:
        forms.alert('Open a floor or structural plan looking down.', title=title)
        return
    labels = ['Dowel centres to grids', 'One wall face offset per panel',
              'Grid chains and overall dimensions (top and left)']
    options = [forms.TemplateListItem(label, checked=True) for label in labels]
    picked = forms.SelectFromList.show(options, multiselect=True, title=title+'  |  '+v.Name,
                                       button_name='Add dimensions', width=490, height=310)
    if not picked:
        return
    choices = [i for i,s in enumerate(labels) if s in picked]
    # Read the type parameter directly across pyRevit IronPython engines.
    types = {}
    for x in DB.FilteredElementCollector(doc).OfClass(DB.DimensionType):
        if x.StyleType != DB.DimensionStyleType.Linear:
            continue
        param = x.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
        name = param.AsString() if param else None
        if name:
            types[name] = x
    if not types:
        forms.alert('No named linear dimension styles found.', title=title)
        return
    def choose(name, purpose):
        if name in types:
            return types[name]
        selected = forms.SelectFromList.show(sorted(types), title='Linear style for '+purpose, button_name='Use style')
        return types.get(selected)
    style = choose(u'/── 2.5 OP_NCP(Decimal)', 'dowels') if 0 in choices or 1 in choices else None
    gridstyle = choose(u'/── 2 OP_NCP(Decimal)', 'grids') if 2 in choices else None
    if (not style and (0 in choices or 1 in choices)) or (not gridstyle and 2 in choices):
        return
    tx = DB.Transaction(doc, title)
    try:
        tx.Start()
        counts, skipped = run(doc, choices, style, gridstyle)
        if sum(counts):
            if tx.Commit()!=DB.TransactionStatus.Committed:
                raise ValueError('Revit could not commit the dimensions.')
        else:
            tx.RollBack()
    except Exception as exc:
        if tx.GetStatus()==DB.TransactionStatus.Started:
            tx.RollBack()
        forms.alert(u'Could not add dimensions.\n'+unicode(exc), title=title)
        return
    msg = 'Added in this plan\n\n'+'\n'.join('%s   %d' % (labels[i],counts[i]) for i in choices)
    if not sum(counts):
        msg = 'No new dimensions needed or no compatible references found.'
    if skipped:
        msg += '\n\nSkipped references or panels (%d)\n'%len(skipped)+'\n'.join(skipped[:10])
    forms.alert(msg, title=title)

if __name__ == '__main__':
    main()
