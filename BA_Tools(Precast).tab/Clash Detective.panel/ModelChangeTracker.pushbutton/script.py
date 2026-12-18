# -*- coding: utf-8 -*-
__persistentengine__ = True
__title__ = 'Model Change\nTracker'
__author__ = 'Bhanu Prakash A'
import os, json, math, hashlib, time, uuid, io
from pyrevit import forms, revit
from pyrevit.api import DB
import imp
coord = imp.load_source('ba_coordination_paths', os.path.join(
    os.path.dirname(os.path.dirname(__file__)), 'ba_coordination_paths.py'))
import ba_monitor as monitor
reload(monitor)
import ba_openings as api
import ba_compare3d
reload(api)
reload(ba_compare3d)
from System import Tuple, String
from System.Windows import Visibility, Thickness, SystemParameters
import re
ResultItem=Tuple[String,String,String,String,String,String,String]
from System.Windows.Controls import TextBlock, CheckBox
from System.Windows.Media import BrushConverter
from System.Windows import TextWrapping
from System.Windows.Input import MouseButton
from System.IO import File
from System.Text import UTF8Encoding

# IronPython 2's ASCII JSON encoder can mistake .NET names containing
# degree or diameter symbols for encoded bytes. Keep JSON Unicode until I/O.
def review_signature(data):
    value=json.dumps(data,ensure_ascii=False,sort_keys=True)
    # Match existing JSON signatures for previously saved reviews.
    value=re.sub(u'[^\x00-\x7e]',lambda m:u'\\u%04x'%ord(m.group()),value)
    return hashlib.sha256(value.encode('utf8')).hexdigest()

def describe(r):
    if not r: return u'Absent'
    dims=u', '.join(u'{} {:g}'.format(k,v) for k,v in sorted(r['params'].items()))
    xyz=lambda values:u', '.join(u'{:.2f}'.format(v) for v in values)
    return u'{} / {}  #{}   {}   |   {} XYZ size ({})   |   Centre ({})'.format(
        r['family'],r['typ'],r['id'],dims,r['source'],xyz([b-a for a,b in zip(r['lo'],r['hi'])]),xyz(r['center']))

def guard(fn):
    def call(self,*args):
        try:
            return fn(self,*args)
        except Exception as exc:
            forms.alert(unicode(exc),title='Model Change Tracker')
    return call

def cell(text,color):
    b=TextBlock()
    b.Text=text
    b.Foreground=BrushConverter().ConvertFromString(color)
    b.TextWrapping=TextWrapping.Wrap
    b.Margin=Thickness(3,1,7,1)
    return b

def csvcell(value):
    s=unicode(value)
    if s.lstrip().startswith(('=','+','-','@')):
        s=u"'"+s
    return u'"'+s.replace('"','""')+u'"'


from System.IO import StreamWriter
from System.Windows import WindowState, Window
from System.Net import WebUtility

def esc(value):
    return WebUtility.HtmlEncode(unicode(value or u''))

def start_page(title,stamp,count,tolerance,scope):
    return u"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>BA Tools | Model changes</title><style>
*{box-sizing:border-box}body{margin:0;background:#090e18;color:#e2ecfc;font:14px/1.5 'Segoe UI',sans-serif}
header{background:#0e0e1a;border-bottom:1px solid #1976d2;padding:20px 4%}
b.logo{display:inline-block;background:#1976d2;color:white;border-radius:8px;padding:8px;margin-right:12px}
h1{font-size:19px;margin:0 0 8px}h2{font-size:16px;margin:0;color:#ffab41}
p{margin:5px 0;overflow-wrap:anywhere}small,footer{color:#b4c7e2}main{max-width:1640px;margin:auto;padding:12px 3%}
article{padding:16px;margin:12px 0 20px;border-radius:8px;background:#111a29;border:1px solid #30425b;break-inside:avoid}
.views,.data{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(285px,100%),1fr));gap:12px;margin:12px 0}
figure{margin:0;padding:8px;background:#0a0f18;border:1px solid #30425b;border-radius:6px;min-width:0}
img{display:block;width:100%;height:auto;object-fit:contain;max-height:56vh;cursor:zoom-in}
figcaption{font-size:12px;font-weight:600;padding:3px 4px 7px}
figure:target{position:fixed;inset:2vh 2vw;z-index:2;box-shadow:0 0 0 100vmax #050912dc}
figure:target img{height:85vh;max-height:85vh;cursor:zoom-out}figure:target a.zoom{pointer-events:none}
a.close{display:none;color:white;text-decoration:none}figure:target a.close{display:block;position:absolute;inset:0;text-align:right;padding:12px;cursor:zoom-out}
.old{color:#ff808a}.new{color:#55e5a8}.panel{color:#ff981e}.warn{color:#ffc173}
.data>div{background:#19273c;padding:10px;border-radius:5px;overflow-wrap:anywhere}
@media print{body,header,article,.data>div{background:white;color:black}small,footer,h2,.old,.new,.panel{color:#182b45}
.views{grid-template-columns:repeat(3,1fr)}.data{grid-template-columns:1fr 1fr}figure:target{position:static;box-shadow:none}figure:target a.zoom{display:block}figure:target a.close{display:none}figcaption{color:white!important}}
</style><header><h1><b class="logo">BA</b>MODEL CHANGE TRACKER</h1><p>"""+esc(title)+u"""</p>
<small>Baseline """+esc(stamp)+u" &nbsp; | &nbsp; Exported "+esc(time.strftime('%Y-%m-%d %H:%M'))+u" &nbsp; | &nbsp; "+esc(scope)+u" &nbsp; | &nbsp; "+unicode(count)+u" elements &nbsp; | &nbsp; "+esc(tolerance)+u""" mm tolerance</small>
<p><b class="old">Previous</b> &nbsp; <b style="color:#6eb6ff">Existing</b> &nbsp; <b style="color:#f382ff">Changed</b> &nbsp; <b class="new">Added</b> &nbsp; <b class="panel">Affected assembly walls</b></p>
<small>All dimensions in mm. Orange walls show current context in both views. Select an image to enlarge it. Assembly matches require review.</small></header><main>"""

def opening_card(number,row,renderer,combined):
    rec=row['new'] or row['old']
    anchor=u'opening-'+unicode(number)
    parts=[u'<article id="'+anchor+u'"><h2>'+u'{:03d}'.format(number)+u' &nbsp; '+esc(row['kind'])+u' &nbsp; '+esc(rec['family'])+u' #'+esc(rec['id'])+u'</h2><p>'+esc(row['link'])+u'</p>']
    parts.append(u'<p><b>Review status</b> &nbsp; '+esc(row['review'])+u' &nbsp; | &nbsp; <b>Owner</b> &nbsp; '+esc(row['owner'] or 'Unassigned')+u'</p><p style="white-space:pre-wrap"><b>Comment</b> &nbsp; '+esc(row['comment'] or 'No comment')+u'</p>')
    failed=False
    if renderer:
        try:
            note=renderer.prepare(row)
            if note:parts.append(u'<small>'+esc(note)+u'</small>')
            parts.append(u'<div class="views">')
            for i,label in enumerate(('Previous','Current','Combined')):
                if i==2 and not combined:continue
                ident=anchor+'-'+str(i)
                title=label
                if i<2:
                    if not row[('old','new')[i]]:title+=' - absent'
                    elif not renderer.items[i]:title+=' - outside section'
                tint=('#ff808a',{'Added':'#55e5a8','Unchanged':'#6eb6ff','Current only':'#35e1dd'}.get(row['kind'],'#f382ff'),'#ff981e')[i]
                parts.append(u'<figure id="'+ident+u'"><figcaption style="color:'+tint+u'">'+title+u'</figcaption>')
                if any(renderer.items[j] for j in range(3) if j==2 or j==i or i==2):
                    try:
                        picture=renderer.png(i)
                        parts.append(u'<a class="zoom" href="#'+ident+u'"><img loading="lazy" alt="'+title+u'" src="data:image/png;base64,'+picture+u'"></a><a class="close" href="#'+anchor+u'">Close image &times;</a>')
                    except Exception as ex:
                        failed=True
                        parts.append(u'<p class="warn">Snapshot failed. '+esc(ex)+u'</p>')
                else:parts.append(u'<p>No visible geometry in this view.</p>')
                parts.append(u'</figure>')
            parts.append(u'</div>')
        except Exception as ex:
            failed=True
            parts.append(u'<p class="warn">Snapshots unavailable. '+esc(ex)+u'</p>')
    parts.append(u'<div class="data">')
    for k,panel,label in [('old','before','Previous'),('new','after','Current')]:
        parts.append(u'<div><b class="'+k+u'">'+label+u'</b><p>'+esc(describe(row[k]))+u'</p><b>Assembly</b> '+esc(', '.join(row[panel]) or 'No match')+u'</div>')
    parts.append(u'</div><p>'+esc(row['notes'])+u'</p>')
    if row.get('_clip'):
        parts.append(u'<small>Section limits XYZ &nbsp; '+u' to '.join(u', '.join(u'{:.1f}'.format(n) for n in p) for p in row['_box'])+u'</small>')
    parts.append(u'</article>')
    return u''.join(parts),failed

import clr
clr.AddReference('System.Windows.Forms')
from System.Windows.Forms import Screen
from System.Windows import Point, PresentationSource
from System.Windows.Interop import WindowInteropHelper
from System.Windows.Controls import Button, DockPanel, StackPanel

def in_scope(row,chosen):
    families=chosen.get(row['_linkId'],{})
    rec=row['new'] or row['old']
    if rec.get('fid') in families:return True
    # Older baselines and removed families may have only a display name.
    return (not rec.get('fid') or not row['new']) and rec['family'] in families.values()

def revit_limits(r):
    records=[p for p in (r['old'],r['new']) if p]
    return [[fn(p[key][i] for p in records)+pad for i in range(3)]
            for key,fn,pad in (('lo',min,-1000.),('hi',max,1000.))]

def api_call(fn):
    def dispatch(self,*args):
        bridge=getattr(self,'bridge',None)
        if bridge is None or bridge.running:return fn(self,*args)
        bridge.post(fn,args)
    return dispatch

class Tracker(forms.WPFWindow):
    bridge=None

    def __init__(self,doc):
        forms.WPFWindow.__init__(self,os.path.join(os.path.dirname(__file__),'tracker.xaml'))
        self.MinWidth=min(self.MinWidth,SystemParameters.WorkArea.Width-24)
        self.MinHeight=min(self.MinHeight,SystemParameters.WorkArea.Height-24)
        self.Width=min(self.Width,SystemParameters.WorkArea.Width-24)
        self.Height=min(self.Height,SystemParameters.WorkArea.Height-24)
        self.doc=doc
        self.coordination=coord.identify(doc)
        self.project.Text=u'BA Tools  |  Model coordination   ·   '+doc.Title
        self.key=monitor.project_key(doc)
        self.root=monitor.folder(self.key)
        if not os.path.isdir(self.root): os.makedirs(self.root)
        self.baselineName=monitor.latest(self.root)
        self.base=None
        if self.baselineName:
            self.base=monitor.read(self.root,self.baselineName)
            if self.base.get('project')!=self.key or self.base.get('schema')!=1:
                raise ValueError('Unrecognised baseline. Check '+self.root)
        try:self.monitorConfig=monitor.options(self.root)
        except Exception:
            self.monitorConfig=dict(enabled=False,alerts=False,tolerance=1.)
            self.monitorError=True
        self.checkOnOpen.IsChecked=self.monitorConfig['enabled']
        self.notifyOnOpen.IsChecked=self.monitorConfig['alerts']
        t=self.monitorConfig['tolerance']
        self.tol.Text=str(int(t)) if t==int(t) else str(t)
        self.checkOnOpen.Click+=self.save_monitor
        self.notifyOnOpen.Click+=self.save_monitor
        self.tol.LostFocus+=self.save_monitor
        self.links=api.links(doc)
        self.linkNames=dict((k,l.Name) for k,l in self.links.items())
        self.pipeRoutes={}
        self.go3d.Click+=self.navigate_revit
        self.selectRevit.Click+=self.navigate_revit
        self.checks=[]
        self.groups={}
        self.read_views()
        self.read_reviews()
        self.Loaded+=self.fit_work_area
        self.SizeChanged+=self.fit_work_area
        self.LocationChanged+=self.fit_work_area
        self.StateChanged+=self.fit_work_area
        self.Closing+=self.remember_close
        for control in (self.saveCamera,self.loadCamera,self.autoCamera):control.Click+=self.camera_action
        self.rows=[]
        self.shown=[]
        self.report=False
        self.same=[]
        self.preview=ba_compare3d.Comparison(self,api)
        module=imp.load_source('ba_overview_tracker',os.path.join(
            os.path.dirname(os.path.dirname(__file__)),'ba_project_overview.py'))
        self.overview=module.Overview(self,globals(),True)

        self.modeBtn.Click+=self.toggle_view
        self.reviewBtn.Click+=self.toggle_view
        self.minBtn.Click+=lambda s,e:setattr(self,'WindowState',WindowState.Minimized)
        self.btn_caption_maximize.Click+=self.maximize
        self.prevBtn.Click+=self.step
        self.nextBtn.Click+=self.step
        self.familySearch.TextChanged+=self.family_filter
        self.htmlBtn.Click+=self.html_toggle
        self.scope.SelectionChanged+=self.html_options
        self.snips.Click+=self.html_options
        self.exportHtml.Click+=self.html_export
        self.reviewFilter.SelectionChanged+=self.filter_rows
        for btn in (self.reviewNext,self.reviewed,self.resolved,self.ignored,self.reactivate,self.saveReview):
            btn.Click+=self.mark_review
        self.kind.SelectionChanged+=self.filter_rows
        self.unchanged.Click+=self.filter_rows
        self.base_label()
        for lid,l in sorted(self.links.items(),key=lambda kv:kv[1].Name):
            fams=api.families(l)
            if self.base and lid in self.base['links']:
                # Retain previously tracked families even after their last instance disappears.
                for key,label in self.base['links'][lid]['families'].items():
                    if key not in fams and label not in fams.values():fams[key]=label
            if not fams: continue
            self.make_group(lid,l,fams)
        if self.base: self.choose('saved')
        if not self.checks: self.choices.Children.Add(cell('No loaded links with matching element families.','#FFBC76'))
        self.baselineBtn.IsEnabled=bool(self.checks)
        self.bar.MouseLeftButtonDown+=self.drag_bar
        self.closeBtn.Click+=lambda s,e:self.Close()
        self.allBtn.Click+=lambda s,e:self.choose('all')
        self.noneBtn.Click+=lambda s,e:self.choose('none')
        self.savedBtn.Click+=lambda s,e:self.choose('saved')
        self.folderBtn.Click+=self.open_folder
        self.baselineBtn.Click+=self.save_baseline
        self.compareBtn.Click+=self.compare
        self.exportBtn.Click+=self.export
        self.results.SelectionChanged+=self.detail
        self.search.TextChanged+=self.filter_rows
        self.impactOnly.Click+=self.filter_rows
        self.filter_rows()
        self.status.Text=self.reviewProblem or self.viewProblem or 'Select links or expand them to choose element families.'

    def set_view(self,show):
        self.reviewCard.Visibility=Visibility.Visible
        if not show:self.setupCard.Visibility=Visibility.Visible

    @guard
    def toggle_view(self,s,e):
        card=self.setupCard if s==self.modeBtn else self.reviewCard
        card.Visibility=Visibility.Collapsed if card.Visibility==Visibility.Visible else Visibility.Visible

    @guard
    def maximize(self,*args):
        self.WindowState=WindowState.Normal if self.WindowState==WindowState.Maximized else WindowState.Maximized

    def read_reviews(self):
        self.reviewRow=None
        self.reviewPath=os.path.join(self.root,'element-reviews.json')
        self.reviews={}
        self.reviewProblem=None
        if os.path.isfile(self.reviewPath):
            try:
                with io.open(self.reviewPath,'r',encoding='utf-8') as f: data=json.load(f)
                if data['project']!=self.key or not isinstance(data['items'],dict):raise ValueError()
                self.reviews=data['items']
            except Exception:
                self.reviewProblem='Cannot read element-reviews.json. The file has been preserved.'

    def read_review(self,r):
        saved=self.reviews.get(r['_key'],{})
        # A subsequent revision of an element needs a fresh review.
        rec=r['new'] or r['old']
        data=[r['kind'],rec['lo'],rec['hi'],rec['family'],rec['typ'],rec.get('params'),rec.get('axis'),rec.get('ends')]
        r['_signature']=review_signature(data)
        r['review']=saved.get('status','Active') if saved.get('signature')==r['_signature'] else 'Active'
        r['comment']=saved.get('comment',u'')
        r['owner']=saved.get('owner',u'')

    def store_review(self,status=None):
        r=self.reviewRow
        if r is None:return
        values=(status or r['review'],self.ownerBox.Text.strip(),self.commentBox.Text.strip())
        if values==(r['review'],r['owner'],r['comment']):return
        if self.reviewProblem:raise ValueError(self.reviewProblem)
        entry=dict(status=values[0],owner=values[1],comment=values[2],signature=r['_signature'])
        items=dict(self.reviews)
        items[r['_key']]=entry
        tmp=self.reviewPath+'.'+uuid.uuid4().hex+'.tmp'
        try:
            File.WriteAllText(tmp,json.dumps(dict(project=self.key,items=items),ensure_ascii=False),UTF8Encoding(False))
            if File.Exists(self.reviewPath):File.Replace(tmp,self.reviewPath,self.reviewPath+'.bak')
            else:File.Move(tmp,self.reviewPath)
        finally:
            if File.Exists(tmp):File.Delete(tmp)
        self.reviews=items
        r['review'],r['owner'],r['comment']=values

    def edit_review(self,r):
        self.reviewRow=r
        self.ownerBox.Text=r['owner'] if r else ''
        self.commentBox.Text=r['comment'] if r else ''
        for ctrl in (self.editor,self.reviewButtons,self.reviewNext):ctrl.IsEnabled=r is not None

    @guard
    def mark_review(self,s,e):
        if not self.reviewRow:return
        i=self.results.SelectedIndex
        self.store_review(s.Tag)
        self.filter_rows()
        if self.shown:
            if s==self.reviewNext and self.reviewFilter.SelectedIndex in (0,2):i+=1
            self.results.SelectedIndex=min(i,len(self.shown)-1)
            self.results.ScrollIntoView(self.results.SelectedItem)
        self.status.Text='Review saved locally.'

    def read_views(self):
        self.viewPath=os.path.join(self.root,'opening-views.json')
        self.views={}
        self.viewProblem=None
        if not os.path.isfile(self.viewPath):return
        try:
            with io.open(self.viewPath,'r',encoding='utf-8') as f:
                saved=json.load(f)
            if saved['project']!=self.key or saved['schema']!=1 or not isinstance(saved['views'],dict):
                raise ValueError('Unexpected view data')
            self.views=saved['views']
            self.autoCamera.IsChecked=bool(saved.get('auto',True))
        except Exception:
            self.viewProblem='Cannot read opening-views.json. The file has been preserved.'
            self.autoCamera.IsChecked=False

    def write_views(self):
        if self.viewProblem:raise ValueError(self.viewProblem)
        data=dict(schema=1,project=self.key,auto=bool(self.autoCamera.IsChecked),views=self.views)
        tmp=self.viewPath+'.'+uuid.uuid4().hex+'.tmp'
        try:
            File.WriteAllText(tmp,json.dumps(data,ensure_ascii=False,allow_nan=False),UTF8Encoding(False))
            if File.Exists(self.viewPath):File.Replace(tmp,self.viewPath,self.viewPath+'.bak')
            else:File.Move(tmp,self.viewPath)
        finally:
            if File.Exists(tmp):File.Delete(tmp)

    def restore_record(self,r):
        item=self.views.get(r.get('_key'))
        if not item:return False
        try:
            az,el,target,span,aspect=item['camera']
            lo,hi=item['limits']
            if any(len(p)!=3 for p in (target,lo,hi)):return False
            numbers=[az,el,span,aspect]+target+lo+hi
            if not all(abs(float(n))<1.e12 for n in numbers):return False
            if span<=0 or aspect<=0 or any(a>=b for a,b in zip(lo,hi)):return False
            origin=self.row_origin(r)
            r['_camera']=[az,el,list(target),span,aspect]
            r['_box']=[[p[i]+origin[i] for i in range(3)] for p in (lo,hi)]
            r['_clip']=bool(item['clip'])
            return True
        except (KeyError,ValueError,TypeError,OverflowError):
            return False

    def row_origin(self,r):
        records=[p for p in (r['old'],r['new']) if p]
        return [(min(p['lo'][i] for p in records)+max(p['hi'][i] for p in records))/2. for i in range(3)]

    def capture_record(self,r,force=False):
        if not r.get('_key') or not r.get('_camera'):return
        if not force and not self.autoCamera.IsChecked:return
        origin=self.row_origin(r)
        limits=[[p[i]-origin[i] for i in range(3)] for p in r['_box']]
        record=dict(camera=list(r['_camera']),limits=limits,clip=bool(r.get('_clip')))
        if not force and record==self.views.get(r['_key']):return
        self.views[r['_key']]=record
        self.write_views()

    @api_call
    @guard
    def navigate_revit(self,s,e):
        from System.Collections.Generic import List
        r=self.preview.row
        if not r or self.results.SelectedIndex<0 or self.shown[self.results.SelectedIndex] is not r:
            raise ValueError('Select a result and wait for the preview.')
        doc=self.doc
        ui=self.uidoc
        host=List[DB.ElementId]()
        refs=List[DB.Reference]()
        for label in r['impact']:
            aid=DB.ElementId(int(label.rsplit('[',1)[1][:-1]))
            a=doc.GetElement(aid)
            if isinstance(a,DB.AssemblyInstance):
                host.Add(aid)
                refs.Add(DB.Reference(a))
        link=doc.GetElement(r['_linkId'])
        linked=link.GetLinkDocument() if link else None
        target=linked.GetElement(r['uid']) if linked and r['new'] else None
        if target:
            try:refs.Add(DB.Reference(target).CreateLinkReference(link))
            except Exception:
                if not host.Count:raise
                target=None
        if s==self.go3d:
            self.preview.flush_box()
            box=DB.BoundingBoxXYZ()
            lo,hi=self.preview.limits if self.sectionOn.IsChecked else revit_limits(r)
            box.Min=DB.XYZ(*[x/304.8 for x in lo])
            box.Max=DB.XYZ(*[x/304.8 for x in hi])
            name='BA Model Change Tracker 3D - '+self.bridge.username
            view=next((v for v in DB.FilteredElementCollector(doc).OfClass(DB.View3D)
                       if v.Name==name and not v.IsTemplate and not v.IsPerspective),None)
            tx=DB.Transaction(doc,'Focus Model Change Tracker 3D')
            try:
                tx.Start()
                if view is None:
                    vt=next(t for t in DB.FilteredElementCollector(doc).OfClass(DB.ViewFamilyType)
                            if t.ViewFamily==DB.ViewFamily.ThreeDimensional)
                    view=DB.View3D.CreateIsometric(doc,vt.Id)
                    view.Name=name
                view.IsSectionBoxActive=True
                view.SetSectionBox(box)
                if tx.Commit()!=DB.TransactionStatus.Committed:
                    raise ValueError('Revit could not update the tracker view.')
            finally:
                if tx.GetStatus()==DB.TransactionStatus.Started:tx.RollBack()
                tx.Dispose()
            ui.ActiveView=view
            for opened in ui.GetOpenUIViews():
                if opened.ViewId==view.Id:opened.ZoomToFit()
        if refs.Count:
            try:ui.Selection.SetReferences(refs)
            except Exception:
                if not host.Count:raise
                ui.Selection.SetElementIds(host)
                target=None
        elif s!=self.go3d:
            raise ValueError('No surviving element or assembly to select. Use Go to Revit 3D for its location.')
        else:ui.Selection.SetElementIds(host)
        self.status.Text='Selected {} assemblies. '.format(host.Count)+('Linked element selected.' if target else 'No linked element selected.')
        self.WindowState=WindowState.Minimized

    def sync_buttons(self):
        r=self.preview.row
        self.go3d.IsEnabled=self.selectRevit.IsEnabled=bool(r)
        self.focusCard.Visibility=Visibility.Visible if r else Visibility.Collapsed
        if r:
            self.focusLink.Text=r['link'].split('.rvt')[0]
            self.focusPanel.Text=', '.join(r['impact']) or 'No affected assembly'
        saved=bool(r and r.get('_key') in self.views)
        self.saveCamera.IsEnabled=bool(r)
        self.loadCamera.IsEnabled=saved
        self.viewState.Text=('Saved view available' if saved else 'No saved view' if r else 'Select an element')

    @api_call
    @guard
    def camera_action(self,s,e):
        v=self.preview
        v.flush_box()
        r=v.row
        if s==self.autoCamera:
            self.write_views()
            if self.autoCamera.IsChecked:
                for row in self.rows+self.same:self.restore_record(row)
                if r and r.get('_key') in self.views:
                    v.row=None
                    v.show(r)
            self.status.Text=('Auto restore on. Adjustments are saved locally.' if self.autoCamera.IsChecked
                              else 'Auto restore off. Use Save camera to keep changes after closing.')
        elif r and s==self.saveCamera:
            v.remember(False)
            self.capture_record(r,True)
            self.status.Text='Saved the camera and section box for this element.'
        elif r and self.restore_record(r):
            v.row=None
            v.show(r)
            self.status.Text='Loaded the saved camera and section box.'
        self.sync_buttons()

    @guard
    def remember_close(self,*args):
        self.store_review()
        self.preview.flush_box()
        self.preview.remember()

    @guard
    def fit_work_area(self,*args):
        if self.WindowState==WindowState.Minimized:return
        margin=Thickness(0.)
        if self.WindowState==WindowState.Maximized and self.IsLoaded:
            hwnd=WindowInteropHelper(self).Handle
            work=Screen.FromHandle(hwnd).WorkingArea
            origin=self.PointToScreen(Point(0.,0.))
            scale=PresentationSource.FromVisual(self).CompositionTarget.TransformToDevice
            # PointToScreen and WorkingArea use device pixels. WPF margins use DIPs.
            margin=Thickness(max(0.,(work.Left-origin.X)/scale.M11),
                             max(0.,(work.Top-origin.Y)/scale.M22),
                             max(0.,self.ActualWidth-(work.Right-origin.X)/scale.M11),
                             max(0.,self.ActualHeight-(work.Bottom-origin.Y)/scale.M22))
        self.workFrame.Margin=margin
        height=self.ActualHeight-margin.Top-margin.Bottom
        self.reviewScroll.MaxHeight=max(105.,min(340.,height-450.))

    def make_group(self,lid,link,fams):
        row=DockPanel()
        row.Margin=Thickness(0,5,0,4)
        button=Button()
        button.Content='+'
        button.Tag=lid
        button.Width=22.
        button.Height=22.
        button.Padding=Thickness(0.)
        button.Margin=Thickness(0,0,4,0)
        button.ToolTip='Expand or collapse the family list'
        button.Click+=self.expand_link
        row.Children.Add(button)
        parent=CheckBox()
        parent.Tag=lid
        parent.Content=cell(link.Name.split('.rvt')[0]+u'  #'+str(link.Id),'#80BCFF')
        parent.ToolTip='Select or clear all element families in this link'
        parent.Click+=self.select_link
        row.Children.Add(parent)
        children=StackPanel()
        children.Margin=Thickness(23,0,0,5)
        children.Visibility=Visibility.Collapsed
        self.choices.Children.Add(row)
        self.choices.Children.Add(children)
        boxes=[]
        for fid,name in sorted(fams.items(),key=lambda kv:kv[1]):
            cb=CheckBox()
            cb.Tag=lid
            cb.Content=cell(name,'#DFE9FC')
            cb.IsChecked=name.lower().startswith('nc-m-wall')
            cb.Click+=self.child_click
            children.Children.Add(cb)
            self.checks.append((lid,fid,name,cb))
            boxes.append(cb)
        self.groups[lid]=dict(header=row,button=button,parent=parent,children=children,boxes=boxes,open=False)
        self.sync_link(lid)

    def sync_link(self,lid):
        group=self.groups[lid]
        count=sum(1 for cb in group['boxes'] if cb.IsChecked)
        total=len(group['boxes'])
        group['parent'].IsChecked=True if count==total else None if count else False
        group['parent'].ToolTip=u'{} of {} selected. Click to select or clear the whole link.'.format(count,total)

    @guard
    def select_link(self,s,e):
        group=self.groups[s.Tag]
        select=not all(cb.IsChecked for cb in group['boxes'])
        for cb in group['boxes']:cb.IsChecked=select
        self.sync_link(s.Tag)
        self.family_scope_changed()

    @guard
    def child_click(self,s,e):
        self.sync_link(s.Tag)
        self.family_scope_changed()

    @guard
    def expand_link(self,s,e):
        g=self.groups[s.Tag]
        g['open']=not g['open']
        self.display_group(g,True,g['open'])

    def display_group(self,g,show,expanded):
        g['header'].Visibility=Visibility.Visible if show else Visibility.Collapsed
        g['children'].Visibility=Visibility.Visible if show and expanded else Visibility.Collapsed
        g['button'].Content=u'\u2212' if expanded else '+'

    @guard
    def family_filter(self,*args):
        pattern=self.familySearch.Text.strip().lower()
        visible=set()
        for lid,fid,name,cb in self.checks:
            hit=pattern in (self.linkNames[lid]+' '+name).lower()
            cb.Visibility=Visibility.Visible if hit else Visibility.Collapsed
            if hit:visible.add(lid)
        for lid,g in self.groups.items():
            self.display_group(g,lid in visible,bool(pattern) or g['open'])

    @guard
    def step(self,s,e):
        i=self.results.SelectedIndex+(1 if s==self.nextBtn else -1)
        if 0<=i<len(self.shown):
            self.results.SelectedIndex=i
            self.results.ScrollIntoView(self.results.SelectedItem)

    def html_rows(self):
        i=self.results.SelectedIndex
        return ([self.shown[i]] if 0<=i<len(self.shown) else [],self.shown,self.rows,self.rows+self.same)[max(0,self.scope.SelectedIndex)]

    @guard
    def html_options(self,*args):
        count=len(self.html_rows())
        self.combined.IsEnabled=bool(self.snips.IsChecked)
        self.htmlCount.Text=u'{} elements in this report'.format(count)
        self.exportHtml.IsEnabled=count>0

    @guard
    def html_toggle(self,*args):
        if not self.html_rows():
            self.scope.SelectedIndex=1 if self.shown else (2 if self.rows else 3)
        self.html_options()
        self.htmlPopup.IsOpen=not self.htmlPopup.IsOpen

    @api_call
    @guard
    def html_export(self,*args):
        self.htmlPopup.IsOpen=False
        self.store_review()
        self.preview.flush_box()
        self.preview.remember()
        self.sync_buttons()
        rows=list(self.html_rows())
        if not rows:return
        path=coord.output(self.coordination,'Model Change Tracker','html')
        if not path:return
        tmp=path+'.'+uuid.uuid4().hex+'.tmp'
        errors=0
        try:
            renderer=ba_compare3d.Snapshots(self.preview) if self.snips.IsChecked else None
            stream=StreamWriter(tmp,False,UTF8Encoding(False))
            try:
                stream.Write(start_page(self.doc.Title,self.base['time'],len(rows),self.testTol,self.scope.SelectedItem.Content))
                with forms.ProgressBar(title='Exporting HTML   {value} / {max_value}',cancellable=True) as progress:
                    for n,row in enumerate(rows):
                        progress.update_progress(n,len(rows))
                        if progress.cancelled:
                            self.status.Text='Export cancelled. No report replaced.'
                            return
                        card,failed=opening_card(n+1,row,renderer,bool(self.combined.IsChecked))
                        stream.Write(card)
                        errors+=int(failed)
                    progress.update_progress(len(rows),len(rows))
                    if progress.cancelled:
                        self.status.Text='Export cancelled.'
                        return
                stream.Write(u'</main></html>')
            finally:
                stream.Dispose()
            File.Move(tmp,path)
            self.status.Text=u'{} elements, {} snapshot errors. Saved to {}'.format(len(rows),errors,path)
        finally:
            if File.Exists(tmp): File.Delete(tmp)

    @guard
    def drag_bar(self,s,e):
        if e.ChangedButton==MouseButton.Left: self.DragMove()

    @guard
    def open_folder(self,*args):
        os.startfile(coord.folder(self.coordination))

    @guard
    def save_monitor(self,s,e):
        current=self.monitorConfig
        try:
            t=float(self.tol.Text.strip())
            if math.isnan(t) or math.isinf(t) or t<0.001:raise ValueError()
        except ValueError:
            t=current['tolerance']
            self.status.Text='Invalid tolerance. Automatic checks retain the last valid value.'
        cfg=dict(enabled=bool(self.checkOnOpen.IsChecked),alerts=bool(self.notifyOnOpen.IsChecked),tolerance=t)
        if cfg!=current:
            try:monitor.write(self.root,'monitor.json',cfg)
            except Exception:
                self.checkOnOpen.IsChecked=current['enabled']
                self.notifyOnOpen.IsChecked=current['alerts']
                raise
            self.monitorConfig=cfg
            self.monitorError=False
        self.open_summary()

    def open_summary(self):
        self.notifyOnOpen.IsEnabled=bool(self.checkOnOpen.IsChecked)
        self.openResult.ToolTip=None
        if getattr(self,'monitorError',False):
            self.openResult.Text='Settings unreadable. Toggle Check on open to reset.'
        elif not self.base:self.openResult.Text='Save a baseline to start automatic checks.'
        elif not self.checkOnOpen.IsChecked:self.openResult.Text='Automatic checks are off for this project.'
        else:
            self.openResult.Text='Next project open will check the saved families.'
            if not os.path.isfile(os.path.join(self.root,'last-open-check.json')):return
            try:
                report=monitor.read(self.root,'last-open-check.json')
                if report['baseline']==self.baselineName and report['project']==self.key:
                    self.openResult.Text=u'{}   |   {:g} mm\n{}'.format(report['time'],report['tolerance'],monitor.summary(report))
                    self.openResult.ToolTip=monitor.details(report)
            except Exception:self.openResult.Text='Last check unavailable. Run Check Changes.'

    def base_label(self):
        self.open_summary()
        b=self.base
        self.savedBtn.IsEnabled=self.compareBtn.IsEnabled=bool(b)
        if b:
            self.baselineText.Text=u"{}    /    {} links    /    {} elements".format(b['time'],len(b['links']),sum(len(g['rows']) for g in b['links'].values()))
        else: self.baselineText.Text='Choose element families and save your first baseline.'

    def choose(self,mode):
        for lid,fid,name,cb in self.checks:
            saved=self.base['links'].get(lid,{}).get('families',{}) if self.base else {}
            cb.IsChecked=mode=='all' or (mode=='saved' and (fid in saved or name in saved.values() or self.base['links'].get(lid,{}).get('whole',False)))

        for lid in self.groups:self.sync_link(lid)
        self.family_scope_changed()

    def family_scope_changed(self):
        if not getattr(self,'report',False):return
        chosen=self.selected()
        self.rows=[r for r in self.testRows if in_scope(r,chosen)]
        self.same=[r for r in self.testSame if in_scope(r,chosen)]
        self.unchanged.IsEnabled=bool(self.same)
        if not self.rows and self.same:self.unchanged.IsChecked=True
        self.filter_rows()
        pending=any(set(ids)-set(self.testScope.get(lid,{})) for lid,ids in chosen.items())
        self.status.Text='Run Check Changes for newly checked families.' if pending else 'Showing checked families only.'
        if not self.rows and not self.same:self.empty.Text=self.status.Text

    def selected(self):
        scope={}
        for lid,fid,name,cb in self.checks:
            if cb.IsChecked: scope.setdefault(lid,{})[fid]=name
        return scope

    def collect(self,scope,comparing=False):
        groups={}
        with forms.ProgressBar(title='Reading element links   {value} / {max_value}',cancellable=True) as progress:
            for n,(lid,chosen) in enumerate(sorted(scope.items())):
                progress.update_progress(n,len(scope))
                if progress.cancelled: return None
                link=self.links.get(lid)
                if link is None or link.GetLinkDocument() is None:
                    raise ValueError('Missing or unloaded link. Reload {} before comparing. No deletions reported.'.format(self.linkNames[lid]))
                d=link.GetLinkDocument()
                if comparing and lid in self.base['links'] and d.ProjectInformation.UniqueId!=self.base['links'][lid]['document']:
                    raise ValueError('Linked project identity changed for '+link.Name+'. Check the link before saving a new baseline.')
                groups[lid]=dict(name=link.Name,document=d.ProjectInformation.UniqueId,
                                 families=chosen,rows=api.scan(link,chosen),
                                 whole=set(api.families(link)).issubset(set(chosen)))
            progress.update_progress(len(scope),len(scope))
            if progress.cancelled: return None
        return groups

    @api_call
    @guard
    def save_baseline(self,*args):
        scope=self.selected()
        if not scope: raise ValueError('Select at least one element family.')
        prompt=u'Save a baseline for {} families in {} linked models?'.format(sum(len(v) for v in scope.values()),len(scope))
        if self.base: prompt+=u' The previous file stays in the folder. Compare first if you need the differences.'
        if not forms.alert(prompt,yes=True,no=True):
            return
        api._catalogs.clear()
        groups=self.collect(scope)
        if groups is None: return
        if not any(g['rows'] for g in groups.values()):
            raise ValueError('No element instances found. Baseline unchanged.')
        walls=api.panels(self.doc)
        for group in groups.values():
            for r in group['rows'].values(): r['panels']=api.affected(r,walls)
        data=dict(schema=1,project=self.key,title=self.doc.Title,time=time.strftime('%Y-%m-%d %H:%M:%S'),links=groups)
        path=os.path.join(self.root,'baseline-'+time.strftime('%Y%m%d-%H%M%S')+'-'+str(int(time.time()*1000))+'-'+uuid.uuid4().hex[:8]+'.json')
        archive=coord.output(self.coordination,'Baseline','json')
        payload=json.dumps(data,ensure_ascii=False)
        coord.write_new(archive,payload,False)
        try:
            coord.write_new(path,payload,False)
        except Exception:
            raise IOError(u'Archive saved to {}. Local baseline update failed. The active baseline has not changed.'.format(archive))
        self.report=False
        self.base=data
        self.baselineName=os.path.basename(path)
        self.base_label()
        self.rows=[]
        self.same=[]
        self.unchanged.IsChecked=False
        self.unchanged.IsEnabled=False
        self.filter_rows()
        self.set_view(False)
        self.status.Text=u'Baseline saved to {}'.format(archive)

    @api_call
    @guard
    def compare(self,*args):
        tol=float(self.tol.Text.strip())
        if math.isnan(tol) or math.isinf(tol) or tol<0.001:
            raise ValueError('Enter a tolerance of at least 0.001 mm.')
        self.rows=[]
        self.same=[]
        self.unchanged.IsChecked=False
        self.unchanged.IsEnabled=False
        self.preview.cache.clear()
        self.overview.refresh(True)
        self.preview.clear_scene()
        api._catalogs.clear()
        self.report=False
        self.filter_rows()
        selected=self.selected()
        if not selected:raise ValueError('Select a link or at least one element family.')
        scope={}
        extras={}
        for lid,chosen in selected.items():
            baseline=self.base['links'].get(lid,{})
            saved=dict(baseline.get('families',{}))
            if baseline.get('whole'):saved.update(api.families(self.links[lid]))
            extras[lid]=set(fid for fid,name in chosen.items() if fid not in saved and name not in saved.values())
            # Keep the baseline scope during matching to avoid spurious deletions.
            scope[lid]=dict(saved)
            scope[lid].update(chosen)
        self.status.Text='Reading linked elements...'
        current=self.collect(scope,True)
        if current is None:
            self.report=False
            self.status.Text='Comparison cancelled.'
            return
        walls=api.panels(self.doc)
        changes=[]
        for lid,group in sorted(current.items()):
            old=self.base['links'].get(lid,{}).get('rows',{})
            new=group['rows']
            def included(uid):
                return in_scope(dict(_linkId=lid,new=new.get(uid),old=old.get(uid)),selected)
            def prepare(row):
                row['_linkId']=lid
                row['_key']=u'|'.join((lid,group['document'],row['uid']))
                self.read_review(row)
                if self.autoCamera.IsChecked:self.restore_record(row)
                return row
            for uid in sorted(set(new)-set(old)):
                if new[uid]['fid'] not in extras[lid]:continue
                rec=new.pop(uid)
                after=api.affected(rec,walls)
                self.same.append(prepare(dict(uid=uid,old=None,new=rec,kind='Current only',
                    notes='Family outside the baseline. Change unknown.',before=[],after=after,impact=after,link=group['name'])))
            diff=api.compare(old,new,tol,walls)
            for uid in sorted(set(new).intersection(old)-set(r['uid'] for r in diff)):
                if not included(uid):continue
                before=old[uid].get('panels',[])
                after=api.affected(new[uid],walls)
                self.same.append(prepare(dict(uid=uid,old=old[uid],new=new[uid],kind='Unchanged',notes='Within tolerance',
                                      before=before,after=after,impact=sorted(set(before+after)),link=group['name'])))
            for row in diff:
                if not included(row['uid']):continue
                row['link']=group['name']
                changes.append(prepare(row))
        self.pipeRoutes=api.pipe_routes(self.doc,changes+self.same)
        self.preview.host_bounds,_=api.ghost_host(self.doc)
        self.testTol=tol
        self.report=True
        self.rows=sorted(changes,key=lambda r:(not r['impact'],r['link'],r['kind']))
        self.testScope=selected
        self.testRows,self.testSame=self.rows,self.same
        self.unchanged.IsEnabled=bool(self.same)
        self.unchanged.IsChecked=bool(self.same and (not self.rows or any(extras.values())))
        self.reviewFilter.SelectedIndex=0
        self.set_view(True)
        self.kind.SelectedIndex=0
        self.search.Clear()
        self.impactOnly.IsChecked=False
        self.filter_rows()
        unknown=sum(r['kind']=='Current only' for r in self.same)
        self.status.Text=u'{} links  |  {:g} mm  |  {} linked pipes  |  {} unverified rows'.format(len(scope),tol,len(self.pipeRoutes),unknown)

    @guard
    def filter_rows(self,*args):
        self.store_review()
        self.edit_review(None)
        previous=self.preview.row
        self.preview.clear()
        self.sync_buttons()
        self.results.Items.Clear()
        self.shown=[]
        query=self.search.Text.strip().lower()
        kind=self.kind.SelectedIndex
        if kind in (6,7) and not self.unchanged.IsChecked:
            if args and args[0]==self.unchanged:
                self.kind.SelectedIndex=0
                return
            self.unchanged.IsChecked=True
        for r in self.rows+(self.same if self.unchanged.IsChecked else []):
            if kind>0 and self.kind.SelectedItem.Content not in r['kind'] and not (kind==5 and r['kind'] in ('Edge','Extents')):continue
            if self.reviewFilter.SelectedIndex>0 and r['review']!=self.reviewFilter.SelectedItem.Content:continue
            if self.impactOnly.IsChecked and not r['impact']: continue
            if query and query not in (r['link']+r['kind']+r['owner']+r['comment']+describe(r['old'])+describe(r['new'])+' '.join(r['impact'])).lower(): continue
            self.shown.append(r)
            rec=r['new'] or r['old']
            color={'Added':'#65E5B0','Deleted':'#FF8B8B','Unchanged':'#6EB6FF','Current only':'#35E1DD'}.get(r['kind'],'#F382FF')
            # Let the list template build controls only for visible rows.
            self.results.Items.Add(ResultItem(u'#'+rec['id'],r['kind'],r['review'],
                u', '.join(r['impact']) or u'No panel match',
                u'[{}] {}'.format(r['link'].split('.rvt')[0],rec['family']),
                u'  |  '.join(x for x in (rec.get('typ'),r['owner'],r['comment']) if x),color))
        self.empty.Visibility=Visibility.Collapsed if self.shown else Visibility.Visible
        self.empty.Text=('No matching rows.' if self.rows or (self.unchanged.IsChecked and self.same) else 'No changes at this tolerance. Check Include unchanged elements to inspect the model.' if self.report else 'Check changes to compare the loaded links with the baseline.')
        self.counts.Text=u'{} shown   /   {} changes     ·     {} potentially affected assemblies'.format(len(self.shown),len(self.rows),len(set(a for r in self.shown for a in r['impact'])))
        self.counts.Text+=u'\n'+u'  |  '.join(u'{} {}'.format(k,sum(1 for r in self.shown if r['review']==k)) for k in ('Active','Reviewed','Resolved','Ignored'))
        self.exportBtn.IsEnabled=bool(self.shown)
        self.overview.refresh()
        self.details.Text='Select a change to compare element dimensions and locations.'
        self.hint.Visibility=Visibility.Collapsed if self.shown else Visibility.Visible
        self.htmlBtn.IsEnabled=bool(self.rows or self.same)
        self.prevBtn.IsEnabled=self.nextBtn.IsEnabled=False
        self.position.Text='0 / 0'
        if self.shown:self.results.SelectedIndex=next((n for n,r in enumerate(self.shown) if r is previous),0)

    @api_call
    @guard
    def detail(self,*args):
        i=self.results.SelectedIndex
        if 0<=i<len(self.shown):
            r=self.shown[i]
            self.prevBtn.IsEnabled=i>0
            self.nextBtn.IsEnabled=i+1<len(self.shown)
            self.position.Text=u'{} / {}'.format(i+1,len(self.shown))
            self.store_review()
            self.edit_review(r)
            self.preview.show(r)
            self.sync_buttons()
            self.details.Text=u'Before    {}\nAfter       {}\n{}\nPanels before    {}\nPanels after       {}'.format(
                describe(r['old']),describe(r['new']),r['notes'],', '.join(r['before']) or '-',', '.join(r['after']) or '-')

    @guard
    def export(self,*args):
        self.store_review()
        path=coord.output(self.coordination,'Model Change Tracker','csv')
        if not path: return
        lines=[u'Baseline,Link,Change,Element ID,Before,After,Details (mm),Assemblies before,Assemblies after,Review status,Owner,Comment']
        for r in self.shown:
            lines.append(u','.join(csvcell(v) for v in (self.base['time'],r['link'],r['kind'],(r['new'] or r['old'])['id'],describe(r['old']),describe(r['new']),r['notes'],', '.join(r['before']),', '.join(r['after']),r['review'],r['owner'],r['comment'])))
        coord.write_new(path,u'\r\n'.join(lines))
        self.status.Text=u'Exported {} rows to {}'.format(len(self.shown),path)

if __name__=='__main__':
    try:
        from Autodesk.Revit.UI import IExternalEventHandler, ExternalEvent, ExternalEventRequest
        class TrackerHandler(IExternalEventHandler):
            def __init__(self,w):
                self.w=w
                self.queue=[]
                self.running=False
                self.event=ExternalEvent.Create(self)
            def GetName(self):return 'BA Model Change Tracker'
            def post(self,fn,args):
                if not self.w:return
                if self.queue and self.queue[-1][0] is fn:return
                self.queue.append((fn,args))
                if len(self.queue)==1:
                    try:
                        if self.event.Raise() in (ExternalEventRequest.Accepted,ExternalEventRequest.Pending):return
                        raise ValueError('Revit is busy. Try again.')
                    except Exception as ex:
                        self.queue=[]
                        self.w.status.Text=unicode(ex)
            def Execute(self,app):
                w=self.w
                try:
                    self.running=True
                    while w and self.w and self.queue:
                        fn,args=self.queue.pop(0)
                        ui=app.ActiveUIDocument
                        if not ui or not w.doc.IsValidObject or not w.doc.Equals(ui.Document):
                            raise ValueError('Activate the original project or reopen Model Change Tracker.')
                        self.username=app.Application.Username
                        w.uidoc=ui
                        fn(w,*args)
                except Exception as ex:
                    self.queue=[]
                    if w:w.status.Text=unicode(ex)
                finally:
                    self.running=False
                    if not self.w:self.event.Dispose()
            def close(self,*args):
                self.w=None
                self.queue=[]
                if not self.running:self.event.Dispose()
        window=Tracker(revit.doc)
        window.bridge=TrackerHandler(window)
        window.Closed+=window.bridge.close
        window.ShowInTaskbar=True
        window.Show()
    except Exception as exc:
        forms.alert(unicode(exc),title='Model Change Tracker')
