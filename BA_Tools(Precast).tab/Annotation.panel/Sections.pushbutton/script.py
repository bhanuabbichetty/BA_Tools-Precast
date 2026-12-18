# -*- coding: utf-8 -*-
"""BA Tools - transfer view-specific detailing into existing section views."""
import os
import re
from collections import Counter
from pyrevit import DB
from System.Collections.Generic import List

M = 304.8
CATS = ['Lines','Detail Items','Detail Groups','Text Notes','<Insulation Batting Lines>',
        'Dimensions','Spot Elevations','Multi-Category Tags','Assembly Tags','Detail Item Tags']
CHOICES = [('Dimensions', [5]), ('Spot elevations', [6]), ('Tags', [7,8,9]),
           ('Detail items and regions', [1]), ('Detail groups (all members)', [2]),
           ('Detail lines', [0]), ('Insulation batting', [4]), ('Text notes', [3])]

class UseLocal(DB.IDuplicateTypeNamesHandler):
    def OnDuplicateTypeNamesFound(self,args):
        return DB.DuplicateTypeAction.UseDestinationTypes

def es(d,u):
    return [e for e in DB.FilteredElementCollector(d).OwnedByView(u.Id).WhereElementIsNotElementType()
            if e.Category and e.Category.Name in CATS]

def xyz(p):
    return [p.X*M,p.Y*M,p.Z*M]

def point(e,u):
    if isinstance(e, DB.IndependentTag):
        return xyz(e.TagHeadPosition)
    if isinstance(e, DB.SpotDimension):
        return xyz(e.Origin)
    if isinstance(e, DB.TextNote):
        return xyz(e.Coord)
    b=e.get_BoundingBox(u)
    if b:return xyz((b.Min+b.Max)*.5)

def sections(d):
    return sorted([u for u in DB.FilteredElementCollector(d).OfClass(DB.ViewSection)
                   if u.ViewType==DB.ViewType.Section and not u.IsTemplate],key=lambda u:u.Name)

def targets(d):
    u=d.ActiveView
    if isinstance(u,DB.ViewSheet):
        return sorted([s for s in (d.GetElement(i) for i in u.GetAllPlacedViews())
                       if s.ViewType==DB.ViewType.Section],key=lambda s:s.Name)
    return [u] if u.ViewType==DB.ViewType.Section else []

def compatible(a,b):
    return (a.ViewDirection.IsAlmostEqualTo(b.ViewDirection) and
            a.RightDirection.IsAlmostEqualTo(b.RightDirection) and
            max(abs(b.ViewDirection.X),abs(b.ViewDirection.Y))>.99999999 and
            abs((a.Origin-b.Origin).DotProduct(b.ViewDirection))*M<1)

def pair(u,refs):
    def key(s):
        return re.sub(r'^.*?\bsection\s*','section ',s.strip().lower())
    same=[r for r in refs if compatible(r,u) and key(r.Name)==key(u.Name)]
    return same[0] if len(same)==1 else None

def witnesses(e):
    ax=e.Curve.Direction
    return sorted(set(round((s.Origin.DotProduct(ax)+k*s.Value/2)*M,1)
                      for s in (list(e.Segments) if e.NumberOfSegments else [e]) for k in [-1,1]))

def duplicates(e,x,ref,v):
    if e.Category.Id!=x.Category.Id:return False
    def near(p,q):
        return abs((p-q).DotProduct(v.RightDirection))*M<1 and abs(p.Z-q.Z)*M<1
    if isinstance(e,DB.SpotDimension):return near(e.Origin,x.Origin)
    if isinstance(e,DB.Dimension):
        a=e.Curve.Direction
        k=a.DotProduct(x.Curve.Direction)
        if abs(k)<.999999:return False
        b=sorted(t*(1 if k>0 else -1) for t in witnesses(x))
        w=witnesses(e)
        linegap=abs((e.Curve.Origin-x.Curve.Origin).DotProduct(a.CrossProduct(v.ViewDirection)))*M
        return linegap<2 and len(w)==len(b) and max(abs(l-r) for l,r in zip(w,b))<=100
    if isinstance(e,DB.CurveElement) and isinstance(x,DB.CurveElement):
        c,d=e.GeometryCurve,x.GeometryCurve
        return any(near(c.GetEndPoint(0),d.GetEndPoint(i)) and near(c.GetEndPoint(1),d.GetEndPoint(1-i))
                   and near(c.Evaluate(.5,True),d.Evaluate(.5,True)) for i in (0,1))
    p,q=point(e,ref),point(x,v)
    if not p or not q:return True
    idx=1 if abs(v.ViewDirection.X)>.9 else 0
    return abs(p[idx]-q[idx])<1 and abs(p[2]-q[2])<1

def plan(ref,v,enabled):
    if not compatible(ref,v) or ref.Document.Equals(v.Document):
        raise ValueError('Use separate projects with matching section planes and directions.')
    existing={}
    for x in es(v.Document,v):
        existing.setdefault(x.Category.Name,[]).append(x)
    todo=[]
    held=[]
    for e in es(ref.Document,ref):
        cat=e.Category.Name
        if cat not in enabled or e.GroupId.Value>=0:continue
        try:
            if isinstance(e,DB.Dimension) and not isinstance(e,DB.SpotDimension) and not isinstance(e.Curve,DB.Line):
                held.append(e.Id.Value)
            elif any(duplicates(e,x,ref,v) for x in existing.get(cat,[])):
                held.append(e.Id.Value)
            else:todo.append(e)
        except Exception:held.append(e.Id.Value)
    return todo,held

def transfer(ref,v,base):
  src,md=ref.Document,v.Document
  if not compatible(ref,v) or src.Equals(md):raise ValueError('Section mismatch')
  opts=DB.CopyPasteOptions()
  opts.SetDuplicateTypeNamesHandler(UseLocal())
  offset=ref.Origin-v.Origin
  idx=1 if abs(v.ViewDirection.X)>.9 else 0
  tr=DB.Transform.CreateTranslation(offset-v.ViewDirection*offset.DotProduct(v.ViewDirection))
  def copy(items):
   ids=List[DB.ElementId]([e.Id for e in items])
   return [md.GetElement(i) for i in DB.ElementTransformUtils.CopyElements(ref,ids,v,tr,opts)]
  cats=CATS
  def gap(a,b):
   return ((a[idx]-b[idx])**2+(a[2]-b[2])**2)**.5
  def typename(e):
   p=e.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
   return p.AsString() if p else ''
  def plane(p):return p+v.ViewDirection*(v.Origin-p).DotProduct(v.ViewDirection)
  def build():
   details=[e for e in base if e.Category.Name in cats[:5]]
   if details:
      copy(details)
      md.Regenerate()
   newitems=es(md,v)
   for e in details:
      if e.Category.Name=='Detail Items':
          p=point(e,ref)
          if not p or not any(x.Category.Name=='Detail Items' and x.Name==e.Name and point(x,v) and gap(p,point(x,v))<1 for x in newitems):
              raise ValueError('Check detail alignment for '+v.Name)
   log=Counter()
   misses=[]
   visible={}
   for obj in DB.FilteredElementCollector(md,v.Id).WhereElementIsNotElementType():
      if obj.Category and not obj.ViewSpecific:visible.setdefault(obj.Category.Name,[]).append(obj)
   def match(h):
      if h.OwnerViewId==ref.Id:
          p=point(h,ref)
          if not p:return None
          matches=[x for x in newitems if x.Category.Id==h.Category.Id and x.Name==h.Name and point(x,v) and gap(p,point(x,v))<1]
          if len(matches)==1:return matches[0]
          return None
      dst=md.GetElement(h.UniqueId)
      if dst and dst.Category and dst.Category.Id==h.Category.Id:return dst
      if h.Category.Name in ['Structural Foundations','Slab Edges','Floors','Walls','Structural Framing','Structural Connections','Generic Models','Windows','Doors','Reveals']:
          b=h.get_BoundingBox(None)
          if not b:return None
          same=[]
          for obj in visible.get(h.Category.Name,[]):
              c=obj.get_BoundingBox(None)
              if c and max(gap(xyz(b.Min),xyz(c.Min)),gap(xyz(b.Max),xyz(c.Max)))<1 and obj.Name==h.Name:same.append(obj)
          if len(same)==1:return same[0]
   def mapped(r):
      h=src.GetElement(r.ElementId)
      dst=match(h)
      if dst is None:return None
      if isinstance(dst,DB.Grid):return DB.Reference(dst)
      if isinstance(dst,DB.CurveElement):return dst.GeometryCurve.Reference
      st=r.ConvertToStableRepresentation(src).replace(h.UniqueId,dst.UniqueId)
      if isinstance(h,DB.FamilyInstance) and isinstance(dst,DB.FamilyInstance):
          st=st.replace(h.Symbol.UniqueId,dst.Symbol.UniqueId)
      rr=DB.Reference.ParseFromStableRepresentation(md,st)
      return rr if rr.ElementId==dst.Id else None
   def tagkey(e):return e.FamilyName,typename(e)
   symbols={tagkey(e):e for e in DB.FilteredElementCollector(md).OfClass(DB.FamilySymbol) if e.Category and e.Category.Name in cats[7:]}
   for tag in base:
      if not isinstance(tag,DB.IndependentTag) or tag.Category.Name not in cats[7:]:continue
      typ=src.GetElement(tag.GetTypeId())
      if tagkey(typ) in symbols:continue
      keys=DB.ElementTransformUtils.CopyElements(src,List[DB.ElementId]([typ.Id]),md,DB.Transform.Identity,opts)
      for k in keys:
          f=md.GetElement(k)
          if isinstance(f,DB.FamilySymbol):symbols[tagkey(f)]=f
   def tagit(e):
      hosts=list(e.GetTaggedLocalElementIds())
      if len(hosts)!=1:raise ValueError('Ambiguous tag host')
      h=src.GetElement(hosts[0])
      dst=match(h)
      if not dst:raise ValueError('no tag host')
      if any(isinstance(x,DB.IndependentTag) and x.Category.Id==e.Category.Id and dst.Id in x.GetTaggedLocalElementIds() for x in newitems):raise ValueError('already tagged')
      sym=symbols[tagkey(src.GetElement(e.GetTypeId()))]
      if not sym.IsActive:sym.Activate()
      tag=DB.IndependentTag.Create(md,sym.Id,v.Id,DB.Reference(dst),e.HasLeader,e.TagOrientation,plane(e.TagHeadPosition))
      if e.HasLeader:
          try:
              oldref=list(e.GetTaggedReferences())[0]
              rr=list(tag.GetTaggedReferences())[0]
              if e.LeaderEndCondition==DB.LeaderEndCondition.Free:
                  tag.LeaderEndCondition=DB.LeaderEndCondition.Free
                  tag.SetLeaderEnd(rr,plane(e.GetLeaderEnd(oldref)))
              if e.HasLeaderElbow(oldref):tag.SetLeaderElbow(rr,plane(e.GetLeaderElbow(oldref)))
          except Exception:pass
      tag.TagHeadPosition=plane(e.TagHeadPosition)
      md.Regenerate()
      if tag.IsOrphaned or not tag.TagText.strip(' ?') or not tag.get_BoundingBox(v):raise ValueError('blank tag')
   dimpoints=witnesses
   styles={typename(e):e for e in DB.FilteredElementCollector(md).OfClass(DB.DimensionType) if typename(e)}
   def dim(e,refs=None):
      ra=DB.ReferenceArray()
      for r in (refs or e.References):
          rr=r if refs else mapped(r)
          if not rr:raise ValueError('missing dim host')
          ra.Append(rr)
      p=plane(e.Curve.Origin)
      z=md.Create.NewDimension(v,DB.Line.CreateBound(p,p+e.Curve.Direction),ra,styles[e.Name])
      md.Regenerate()
      bb=z.get_BoundingBox(v)
      if not z.AreReferencesAvailable or z.References.Size!=ra.Size or z.NumberOfSegments!=e.NumberOfSegments or not z.get_BoundingBox(v):raise ValueError('invalid %s %s %s %s'%(z.AreReferencesAvailable,z.NumberOfSegments,bool(z.get_BoundingBox(v)),z.Value))
      a,b=dimpoints(e),dimpoints(z)
      if e.Curve.Direction.DotProduct(z.Curve.Direction)<0:b=sorted(-x for x in b)
      if len(a)!=len(b) or max(abs(x-y) for x,y in zip(a,b))>100:raise ValueError('changed span')
      for s,t in zip(list(e.Segments) if e.NumberOfSegments else [e],list(z.Segments) if z.NumberOfSegments else [z]):
          if not t.Value or t.Value*M<0.1:raise ValueError('zero span')
          try:
              if t.IsTextPositionAdjustable():t.TextPosition=t.Origin+(s.TextPosition-s.Origin)
          except:pass
   for e in base:
      if e.Category.Name not in ['Dimensions']+cats[7:]:continue
      sub=DB.SubTransaction(md)
      sub.Start()
      try:
          if isinstance(e,DB.IndependentTag):tagit(e)
          else:dim(e)
          sub.Commit()
          log[e.Category.Name]+=1
      except Exception as exc:
          if sub.GetStatus()==DB.TransactionStatus.Started:sub.RollBack()
          log[str(exc)[:45]]+=1
          misses.append(e.Id.Value)
   opt=DB.Options()
   opt.ComputeReferences=True
   opt.DetailLevel=DB.ViewDetailLevel.Fine
   faces={}
   def flat(h):
      if h.Id.Value not in faces:
          fs=[]
          for g in h.get_Geometry(opt) or []:
              if isinstance(g,DB.Solid):
                  for f in g.Faces:
                      if isinstance(f,DB.PlanarFace) and f.Reference:fs.append(f)
          faces[h.Id.Value]=fs
      return faces[h.Id.Value]
   def spot(e):
      h=match(src.GetElement(list(e.References)[0].ElementId))
      if not h:raise ValueError('spot host missing')
      choices=[]
      for f in flat(h):
          if f.FaceNormal.Z<.99999:continue
          b=h.get_BoundingBox(None)
          mid=(b.Min+b.Max)*.5
          a=f.Project(e.Origin) or f.Project(e.Origin+v.ViewDirection*(mid-e.Origin).DotProduct(v.ViewDirection))
          if a and a.Distance*M<200:choices.append((a.Distance,f,a.XYZPoint))
      if not choices:raise ValueError('spot top missing')
      _,f,p=min(choices,key=lambda x:x[0])
      z=md.Create.NewSpotElevation(v,f.Reference,p,p+(e.LeaderShoulderPosition-e.Origin),p+(e.LeaderEndPosition-e.Origin),p,True)
      if e.Name not in styles:
          keys=DB.ElementTransformUtils.CopyElements(src,List[DB.ElementId]([e.GetTypeId()]),md,DB.Transform.Identity,opts)
          for k in keys:
              typ=md.GetElement(k)
              if isinstance(typ,DB.SpotDimensionType):styles[typename(typ)]=typ
      if e.Name in styles:z.ChangeTypeId(styles[e.Name].Id)
      log['spot '+z.Name]+=1
      md.Regenerate()
      if not z.get_BoundingBox(v):raise ValueError('spot hidden')
   def alternative(e):
      ax=e.Curve.Direction
      pts=dimpoints(e)
      pool=[]
      fallback=[]
      for r in e.References:
          h=match(src.GetElement(r.ElementId))
          if not h:raise ValueError('missing')
          if isinstance(h,DB.Level):
              pool.append((h.ProjectElevation*ax.Z*M,DB.Reference(h)))
          elif isinstance(h,DB.CurveElement):
              pool.append((h.GeometryCurve.GetEndPoint(0).DotProduct(ax)*M,h.GeometryCurve.Reference))
          else:
              try:
                  rr=mapped(r)
                  if rr:fallback.append(rr)
              except:pass
              if isinstance(h,DB.FamilyInstance):
                  for g in h.get_Geometry(opt) or []:
                      if isinstance(g,DB.GeometryInstance):
                          for sol in g.GetSymbolGeometry():
                              if isinstance(sol,DB.Solid):
                                  for sf in sol.Faces:
                                      if isinstance(sf,DB.PlanarFace) and sf.Reference and abs(g.Transform.OfVector(sf.FaceNormal).DotProduct(ax))>.999999:
                                          pool.append((g.Transform.OfPoint(sf.Origin).DotProduct(ax)*M,sf.Reference))
              for f in flat(h):
                  if abs(f.FaceNormal.DotProduct(ax))>.999999:
                      pool.append((f.Origin.DotProduct(ax)*M,f.Reference))
      refs=[]
      needed=Counter(match(src.GetElement(r.ElementId)).Id.Value for r in e.References)
      for x in pts:
          opt2=[(abs(x-y),r) for y,r in pool if abs(x-y)<.9 and needed[r.ElementId.Value]>0]
          if not opt2:continue
          refs.append(min(opt2,key=lambda t:t[0])[1])
          needed[refs[-1].ElementId.Value]-=1
      for rr in fallback:
          if needed[rr.ElementId.Value]>0 and all(rr.ConvertToStableRepresentation(md)!=a.ConvertToStableRepresentation(md) for a in refs):
              refs.append(rr)
              needed[rr.ElementId.Value]-=1
      if sorted(r.ElementId.Value for r in refs)!=sorted(match(src.GetElement(r.ElementId)).Id.Value for r in e.References):raise ValueError('wrong hosts')
      dim(e,refs)
   for e in base:
      if e.Category.Name!='Spot Elevations' and not (e.Category.Name=='Dimensions' and e.Id.Value in misses):continue
      sub=DB.SubTransaction(md)
      sub.Start()
      try:
          if e.Category.Name=='Spot Elevations':spot(e)
          else:alternative(e)
          sub.Commit()
          if e.Id.Value in misses:misses.remove(e.Id.Value)
          log['extra '+e.Category.Name]+=1
      except Exception as exc:
          if sub.GetStatus()==DB.TransactionStatus.Started:sub.RollBack()
          if e.Id.Value not in misses:misses.append(e.Id.Value)
          log['retry '+str(exc)[:40]]+=1
   def exact(e):
      ax=e.Curve.Direction
      pts=dimpoints(e)
      opts2={}
      for r in e.References:
          h=src.GetElement(r.ElementId)
          cat=h.Category.Name
          dst=match(h)
          if dst:objs=[dst]
          elif cat in ['Walls','Floors','Slab Edges','Structural Foundations','Structural Framing','Reveals','Structural Connections','Generic Models']:
              objs=visible.get(cat,[])
          else:raise ValueError()
          for obj in objs:
              if isinstance(obj,DB.Level):
                  data=[(obj.ProjectElevation*M*ax.Z,DB.Reference(obj))]
              else:
                  if not dst:
                      a=h.get_BoundingBox(None)
                      b=obj.get_BoundingBox(None)
                      if not a or not b or any(x>y+.003 for x,y in zip([a.Min.X,a.Min.Y,a.Min.Z,b.Min.X,b.Min.Y,b.Min.Z],[b.Max.X,b.Max.Y,b.Max.Z,a.Max.X,a.Max.Y,a.Max.Z])):continue
                  data=[]
                  for f in flat(obj):
                      if abs(f.FaceNormal.DotProduct(ax))<.999999:continue
                      if not dst:
                          mesh=f.Triangulate()
                          depths=[(p-v.Origin).DotProduct(v.ViewDirection) for p in mesh.Vertices]
                          if not depths or min(depths)>.003 or max(depths)<-.003:continue
                      data.append((f.Origin.DotProduct(ax)*M,f.Reference))
              for y,rr in data:
                  for x in pts:
                      if abs(x-y)<.5:opts2.setdefault(x,{})[obj.Id.Value]=rr
      if any(len(opts2.get(x,{}))!=1 for x in pts):raise ValueError()
      refs=[list(opts2[x].values())[0] for x in pts]
      if sorted(md.GetElement(r.ElementId).Category.Name for r in refs)!=sorted(src.GetElement(r.ElementId).Category.Name for r in e.References):raise ValueError()
      dim(e,refs)
   for e in base:
      if e.Category.Name!='Dimensions' or e.Id.Value not in misses:continue
      sub=DB.SubTransaction(md)
      sub.Start()
      try:
          exact(e)
          sub.Commit()
          misses.remove(e.Id.Value)
          log['exact']+=1
      except Exception:
          if sub.GetStatus()==DB.TransactionStatus.Started:sub.RollBack()
   return misses
  return build()

def execute(doc,jobs):
    if any(not v.Document.Equals(doc) or v.Id not in [u.Id for u in targets(doc)] for ref,v,items in jobs):
        raise ValueError('Destination changed. Reopen Sections.')
    t=DB.Transaction(doc,'BA Tools - Section annotations')
    t.Start()
    results=[]
    try:
        for ref,v,items in jobs:
            before=set(e.Id.Value for e in es(doc,v))
            missing=transfer(ref,v,items)
            doc.Regenerate()
            added=[x for x in es(doc,v) if x.Id.Value not in before]
            review=[x.Id.Value for x in added if isinstance(x,DB.Dimension) and not x.get_BoundingBox(v)]
            results.append((v.Name,Counter(x.Category.Name for x in added),missing,review))
        if not any(row[1] for row in results):t.RollBack()
        elif t.Commit()!=DB.TransactionStatus.Committed:raise ValueError('Revit cancelled the transfer.')
        return results
    finally:
        if t.GetStatus()==DB.TransactionStatus.Started:t.RollBack()

def dialog(doc,owner,path):
    import clr
    for lib in ('PresentationFramework','PresentationCore','WindowsBase'):clr.AddReference(lib)
    from System.IO import File
    from System.Windows import Thickness,GridLength,SystemParameters
    from System.Windows.Controls import Grid,ColumnDefinition,CheckBox,ComboBox
    from System.Windows.Markup import XamlReader
    from System.Windows.Interop import WindowInteropHelper
    win=XamlReader.Parse(File.ReadAllText(path))
    if owner:WindowInteropHelper(win).Owner=owner
    win.MaxHeight=SystemParameters.WorkArea.Height-16
    win.MaxWidth=SystemParameters.WorkArea.Width-16
    c=win.FindName
    views=targets(doc)
    docs=[d for d in doc.Application.Documents if not d.IsLinked and not d.IsFamilyDocument and not d.Equals(doc)]
    if not views:raise ValueError('Open a section or a sheet containing sections in the destination project.')
    if not docs:raise ValueError('Open the reference project as well, then run Sections in the destination project.')
    c('target').Text=doc.Title+u'  /  '+getattr(doc.ActiveView,'SheetNumber','')+' '+doc.ActiveView.Name
    rows=[]
    boxes=[]
    jobs=[]
    def reset(*args):
        del jobs[:]
        c('create').IsEnabled=False
        c('report').Text='Preview counts candidates. Live references are checked on creation.'
        c('status').Text='Choose section pairs and preview.'
    def checkbox(label,on):
        b=CheckBox()
        b.Content=label
        b.Style=win.FindResource('DarkCheckBox')
        b.Margin=Thickness(0,5,6,5)
        b.IsChecked=on
        b.Checked+=reset
        b.Unchecked+=reset
        return b
    for label,keys in CHOICES:
        b=checkbox(label,True)
        boxes.append((b,keys))
        c('choices').Children.Add(b)
    def refresh(*args):
        reset()
        del rows[:]
        c('pairs').Children.Clear()
        refs=sections(docs[c('projects').SelectedIndex])
        for v in views:
            options=[r for r in refs if compatible(r,v)]
            best=pair(v,options)
            g=Grid()
            for i in range(2):g.ColumnDefinitions.Add(ColumnDefinition())
            cb=checkbox(v.Name+'  (1:'+str(v.Scale)+')',best is not None)
            cb.ToolTip=v.Name
            cb.IsEnabled=bool(options)
            pick=ComboBox()
            pick.Style=win.FindResource('DarkPicker')
            pick.Margin=Thickness(0,3,0,3)
            pick.Items.Add('Choose reference' if options else 'No matching cut plane')
            for r in options:pick.Items.Add(r.Name+'  (1:'+str(r.Scale)+')')
            pick.SelectedIndex=options.index(best)+1 if best else 0
            pick.IsEnabled=bool(options)
            pick.SelectionChanged+=reset
            Grid.SetColumn(pick,1)
            g.Children.Add(cb)
            g.Children.Add(pick)
            c('pairs').Children.Add(g)
            rows.append((v,cb,pick,options))
    for d in docs:c('projects').Items.Add(d.Title)
    c('projects').SelectionChanged+=refresh
    c('projects').SelectedIndex=0
    def preview(*args):
        reset()
        try:
            enabled=set(CATS[i] for b,ids in boxes if b.IsChecked for i in ids)
            if not enabled:raise ValueError('Choose an annotation category.')
            lines=[]
            for v,cb,pick,options in rows:
                if not cb.IsChecked:continue
                if pick.SelectedIndex<1:raise ValueError('Choose a reference for '+v.Name)
                ref=options[pick.SelectedIndex-1]
                items,held=plan(ref,v,enabled)
                counts=Counter(e.Category.Name for e in items)
                lines.append(u'{}  /  {} candidates, {} held back{}'.format(v.Name,len(items),len(held),'  (scale differs)' if v.Scale!=ref.Scale else ''))
                lines.append(', '.join('{} {}'.format(n,k) for k,n in sorted(counts.items())))
                if items:jobs.append((ref,v,items))
            c('report').Text='\n'.join(lines) or 'Select a section pair.'
            c('create').IsEnabled=bool(jobs)
            c('status').Text='{} candidates in {} sections. One Undo.'.format(sum(len(j[2]) for j in jobs),len(jobs)) if jobs else 'No candidates. Check pairs, options and existing annotations.'
        except Exception as err:
            reset()
            c('status').Text=str(err)
    def accept(*args):
        if jobs:win.DialogResult=True
    def drag(sender,event):
        if event.LeftButton.ToString()=='Pressed':win.DragMove()
    c('preview').Click+=preview
    c('create').Click+=accept
    c('headerDragArea').MouseLeftButtonDown+=drag
    c('btnClose').IsCancel=True
    return win,jobs

def main():
    from pyrevit import revit,forms
    doc=revit.doc
    try:
        win,jobs=dialog(doc,revit.uidoc.Application.MainWindowHandle,os.path.join(os.path.dirname(__file__),'Sections.xaml'))
        if not win.ShowDialog() or not jobs:return
        rows=execute(doc,jobs)
        for name,added,missing,review in rows:
            print(name)
            for key,n in sorted(added.items()):print('{}  {}'.format(n,key))
            if missing:print('Skipped source IDs: '+', '.join(map(str,missing)))
            if review:print('Check visibility of destination IDs: '+', '.join(map(str,review)))
        forms.alert('\n'.join('{}  |  {} added, {} skipped, {} to check'.format(n,sum(a.values()),len(m),len(r)) for n,a,m,r in rows)+'\n\nReview placement and dimensions before issue.',title='Sections')
    except Exception as err:forms.alert(str(err),title='Sections')

if __name__=='__main__':main()

