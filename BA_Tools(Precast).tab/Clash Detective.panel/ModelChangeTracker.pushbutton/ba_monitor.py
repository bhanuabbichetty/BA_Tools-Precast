# -*- coding: utf-8 -*-
"""Local project-open comparison. No model transactions or cloud requests."""
import hashlib, io, json, math, os, time, uuid
from System.IO import File
from System.Text import UTF8Encoding
from System.Diagnostics import Stopwatch
from pyrevit.api import DB

def project_key(doc):
    path=doc.PathName
    if doc.IsWorkshared:
        try:
            path=str(doc.WorksharingCentralGUID)
            if not path.strip('0-'):
                raise ValueError()
        except Exception:
            path=DB.ModelPathUtils.ConvertModelPathToUserVisiblePath(doc.GetWorksharingCentralModelPath())
    if not path:
        raise ValueError('Save the host project before tracking its elements.')
    return hashlib.sha256((doc.ProjectInformation.UniqueId+'|'+path.lower()).encode('utf8')).hexdigest()[:24]

def folder(key):
    return os.path.join(os.environ['LOCALAPPDATA'],'BA_Tools','OpeningTracker',key)

def latest(root):
    names=[n for n in os.listdir(root) if n.startswith('baseline-') and n.endswith('.json')]
    return max(names) if names else None

def read(root,name):
    with io.open(os.path.join(root,name),'r',encoding='utf-8') as fp:
        return json.load(fp)

def write(root,name,data):
    path=os.path.join(root,name)
    tmp=path+'.'+uuid.uuid4().hex+'.tmp'
    try:
        File.WriteAllText(tmp,json.dumps(data,ensure_ascii=False),UTF8Encoding(False))
        if File.Exists(path):File.Replace(tmp,path,path+'.bak')
        else:File.Move(tmp,path)
    finally:
        if File.Exists(tmp):File.Delete(tmp)

def options(root):
    if not os.path.isfile(os.path.join(root,'monitor.json')):
        return dict(enabled=True,alerts=True,tolerance=1.)
    cfg=read(root,'monitor.json')
    t=float(cfg['tolerance'])
    if not (0.001<=t and not math.isinf(t)):raise ValueError('Invalid monitor tolerance')
    return dict(enabled=bool(cfg['enabled']),alerts=bool(cfg['alerts']),tolerance=t)

def summary(report):
    if report.get('error'):return 'Check incomplete. Open Model Change Tracker for details.'
    msg='Changes: {}   |   Links checked: {}   |   Potentially affected assemblies: {}'.format(
        report['total'],report['checked'],len(report['panels']))
    if report['skipped']:msg+='   |   Not checked: {}'.format(len(report['skipped']))
    return msg

def details(report):
    if report.get('error'):return report['error']
    lines=[u'{} mm tolerance'.format(report['tolerance'])]
    for row in report['links']:
        lines.append(u'{}   +{} added, {} changed, {} removed'.format(row['name'],row['added'],row['edited'],row['removed']))
    for row in report['skipped']:
        lines.append(u'Not checked: {} - {}'.format(row['name'],row['reason']))
    if report['panels']:lines.append(u'Assemblies: '+u', '.join(report['panels'][:8]))
    return u'\n'.join(lines)

def run_steps(doc,api,base,report):
    links=api.links(doc)
    walls=None
    panels=set()
    report.update(total=0,checked=0,links=[],skipped=[],panels=[])
    for lid,group in sorted(base['links'].items()):
        yield None
        name=group['name']
        try:
            link=links.get(lid)
            other=link.GetLinkDocument() if link else None
            if other is None:raise ValueError('Missing or unloaded')
            if other.ProjectInformation.UniqueId!=group['document']:raise ValueError('Different linked project')
            current={}
            for _ in api.scan_steps(link,group['families'],current,True,group.get('whole',False)):
                yield None
            if not link.IsValidObject or not other.IsValidObject or not other.Equals(link.GetLinkDocument()):
                raise ValueError('Link reloaded during check')
            old=group['rows']
            if other.IsWorkshared and set(old)-set(current):
                if any(not w.IsOpen for w in DB.FilteredWorksetCollector(other).OfKind(DB.WorksetKind.UserWorkset)):
                    raise ValueError('Closed worksets. Cannot verify removals')
            if walls is None:
                collected=[]
                for _ in api.panel_steps(doc,collected):yield None
                walls=collected
            items=[]
            affected=set()
            ids=sorted(set(old)|set(current))
            for start in range(0,len(ids),100):
                batch=ids[start:start+100]
                for change in api.compare(dict((k,old[k]) for k in batch if k in old),
                                          dict((k,current[k]) for k in batch if k in current),
                                          report['tolerance'],walls):
                    rec=change['new'] or change['old']
                    affected.update(change['impact'])
                    items.append(dict(uid=change['uid'],id=rec['id'],family=rec['family'],
                                      kind=change['kind'],panels=change['impact']))
                yield None
            added=sum(x['kind']=='Added' for x in items)
            removed=sum(x['kind']=='Deleted' for x in items)
            report['links'].append(dict(name=name,uid=lid,added=added,removed=removed,
                edited=len(items)-added-removed,changes=items))
            panels.update(affected)
            report['total']+=len(items)
            report['checked']+=1
        except Exception as exc:
            report['skipped'].append(dict(name=name,reason=unicode(exc)[:240]))
    report['panels']=sorted(panels)

def banner(owner,title,report):
    # Owned, non-modal and non-activating. No Idling or model callbacks.
    import clr
    clr.AddReference('PresentationFramework')
    clr.AddReference('PresentationCore')
    clr.AddReference('WindowsBase')
    clr.AddReference('System.Windows.Forms')
    from System import TimeSpan
    from System.Windows.Forms import Screen
    from System.Windows.Markup import XamlReader
    from System.Windows.Interop import WindowInteropHelper, HwndSource
    from System.Windows.Threading import DispatcherTimer
    win=XamlReader.Parse('''<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        Title="BA Tools - Model Change Tracker" Width="398" SizeToContent="Height"
        ShowActivated="False" ShowInTaskbar="False" WindowStyle="None" ResizeMode="NoResize"
        Background="#101827" Foreground="White" FontFamily="Segoe UI" FontSize="12">
      <Border BorderBrush="#247ED2" BorderThickness="1,3,1,1" Padding="14,10">
        <StackPanel>
          <DockPanel>
            <Button Name="Dismiss" DockPanel.Dock="Right" Content="Dismiss" Padding="9,3" Focusable="False"
                    Background="#1D304B" Foreground="White" BorderThickness="0"/>
            <TextBlock Text="BA   |   MODEL CHANGE TRACKER" FontWeight="Bold" Foreground="#FF9B24" VerticalAlignment="Center"/>
          </DockPanel>
          <TextBlock Name="Project" Foreground="#9BCBFF" TextTrimming="CharacterEllipsis" Margin="0,6,0,3"/>
          <TextBlock Name="Counts" FontWeight="SemiBold" TextWrapping="Wrap"/>
          <TextBlock Name="Detail" TextWrapping="Wrap" Foreground="#D7E6FB" Margin="0,4,0,0" MaxHeight="58"/>
        </StackPanel>
      </Border>
    </Window>''')
    win.FindName('Project').Text=title
    win.FindName('Counts').Text=summary(report)
    first=next((c for g in report.get('links',[]) for c in g['changes']),None)
    if first:
        line=u'{}  #{}  |  {}'.format(first['family'],first['id'],first['kind'])
        if first['panels']:line+=u'\nAssembly: '+first['panels'][0]
    elif report.get('skipped'):line=u'Check link: '+report['skipped'][0]['name']
    else:line='Open Model Change Tracker to review the check.'
    win.FindName('Detail').Text=line
    helper=WindowInteropHelper(win)
    helper.Owner=owner
    area=Screen.FromHandle(owner).WorkingArea
    source=HwndSource.FromHwnd(helper.EnsureHandle())
    scale=source.CompositionTarget.TransformFromDevice
    win.Left=area.Right*scale.M11-win.Width-20.
    win.Top=area.Top*scale.M22+55.
    timer=DispatcherTimer()
    timer.Interval=TimeSpan.FromSeconds(14)
    def dismiss(*args):
        timer.Stop()
        win.Close()
    def closed(*args):
        timer.Stop()
        timer.Tick-=dismiss
        win.FindName('Dismiss').Click-=dismiss
        win.Closed-=closed
    win.Closed+=closed
    win.FindName('Dismiss').Click+=dismiss
    timer.Tick+=dismiss
    win.Show()
    timer.Start()
    return win

def announce(ui,title,report,toast):
    result={}
    try:
        banner(ui.MainWindowHandle,title,report)
        result['revit']='shown'
    except Exception as exc:
        result['revit']='Failed: '+unicode(exc)[:250]
    try:
        # No project or family strings are passed to the shell-based helper.
        toast(summary(report).replace('   |   ','. '),title='BA Tools - Model Change Tracker')
        result['windows']='requested'
    except Exception as exc:
        result['windows']='Failed: '+unicode(exc)[:250]
    return result

class OpenCheck(object):
    def __init__(self,ui,doc,api,notify,key,root,name,cfg):
        self.ui,self.doc,self.api,self.notify=ui,doc,api,notify
        self.key,self.root,self.name,self.cfg=key,root,name,cfg
        self.report=dict(project=key,baseline=name,tolerance=cfg['tolerance'])
        self.steps=None
        self.busy=False
        self.tick=self.idle

    def idle(self,sender,event):
        if self.busy:return
        self.busy=True
        try:
            if not self.doc.IsValidObject:
                self.ui.Idling-=self.tick
                return
            if self.doc.IsModifiable:return
            if self.steps is None:
                data=read(self.root,self.name)
                if data.get('schema')!=1 or data.get('project')!=self.key:
                    raise ValueError('Project or baseline format mismatch')
                self.steps=run_steps(self.doc,self.api,data,self.report)
            clock=Stopwatch.StartNew()
            while clock.ElapsedMilliseconds<35:
                next(self.steps)
            return
        except StopIteration:pass
        except Exception as exc:self.report['error']=unicode(exc)[:320]
        finally:self.busy=False
        self.ui.Idling-=self.tick
        try:
            cfg=options(self.root)
            if not cfg['enabled'] or latest(self.root)!=self.name:return
            self.report['time']=time.strftime('%Y-%m-%d %H:%M:%S')
            if cfg['alerts'] and (self.report.get('error') or self.report['total'] or self.report['skipped']):
                self.report['notification']=announce(self.ui,self.doc.Title,self.report,self.notify)
            else:
                self.report['notification']='disabled' if not cfg['alerts'] else 'no changes'
            write(self.root,'last-open-check.json',self.report)
        except Exception as exc:
            if self.cfg['alerts'] and 'notification' not in self.report:
                self.report['error']=unicode(exc)[:250]
                announce(self.ui,'Model Change Tracker',self.report,self.notify)

def schedule(ui,doc,api,notify):
    if doc is None or doc.IsFamilyDocument or doc.IsLinked or not doc.PathName:return
    key=project_key(doc)
    root=folder(key)
    if not os.path.isdir(root):return
    name=latest(root)
    if not name:return
    cfg=options(root)
    if not cfg['enabled']:return
    job=OpenCheck(ui,doc,api,notify,key,root,name,cfg)
    ui.Idling+=job.tick
    return job
