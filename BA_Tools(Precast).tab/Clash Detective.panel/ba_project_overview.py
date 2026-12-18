# -*- coding: utf-8 -*-
"""Shared project overview. All model calls run in the parent tool's ExternalEvent."""
import math
import time
from System import Array, Int32, TimeSpan
from System.Collections.Generic import List
from System.Windows import Visibility, Thickness
from System.Windows.Controls import Grid, ContextMenu, MenuItem
from System.Windows.Input import MouseButton
from System.Windows.Markup import XamlReader
from System.Windows.Media import Color, SolidColorBrush, Int32Collection
from System.Windows.Media.Media3D import (Point3D, Point3DCollection, Vector3D,
    OrthographicCamera, MeshGeometry3D, GeometryModel3D, Model3DGroup,
    ModelVisual3D, AmbientLight, DirectionalLight, DiffuseMaterial)
from System.Windows.Threading import DispatcherTimer

ORANGE=(255,149,27)
BLUE=(55,158,255)
RED=(255,77,97)
GREEN=(58,224,150)
PURPLE=(207,114,255)
YELLOW=(255,218,73)
GREY=(156,177,207)
CYAN=(38,225,218)
LIMIT=340000
PINS=[(1,0,0),(0,1,0),(-1,0,0),(0,-1,0),(0,0,1),(0,0,-1)]
FACES=[4,0,1,4,1,2,4,2,3,4,3,0,5,1,0,5,2,1,5,3,2,5,0,3]

LAYOUT="""<Grid xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
 xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml" Background="#0A0F18" ClipToBounds="True">
<Grid.RowDefinitions><RowDefinition Height="Auto"/><RowDefinition/><RowDefinition Height="Auto"/></Grid.RowDefinitions>
<WrapPanel HorizontalAlignment="Center" Margin="0,5">
<Button Name="fit" Content="Fit all" Margin="2" Padding="8,4"/>
<Button Name="iso" Content="3D" Margin="2" Padding="8,4"/>
<Button Name="top" Content="Top" Margin="2" Padding="8,4"/>
<CheckBox Name="markers" Content="Markers" Foreground="#DDEBFF" IsChecked="True" VerticalAlignment="Center" Margin="7,0"/>
<CheckBox Name="context" Content="Host" Foreground="#DDEBFF" IsChecked="True" VerticalAlignment="Center" Margin="5,0"/>
</WrapPanel>
<Grid Name="stage" Grid.Row="1" Background="#0A0F18" ClipToBounds="True">
<Viewport3D Name="geometry" IsHitTestVisible="False"/>
<Viewport3D Name="pins" IsHitTestVisible="False"/>
</Grid>
<StackPanel Grid.Row="2" Margin="6,5">
<WrapPanel Name="legend" HorizontalAlignment="Center"/>
<TextBlock Name="info" Foreground="#ACBFDA" TextAlignment="Center" TextWrapping="Wrap" Margin="0,4,0,0"/>
</StackPanel></Grid>"""

def change_color(k):
    if 'Moved' in k:return PURPLE
    if 'Resized' in k or 'Extents' in k:return YELLOW
    return {'Added':GREEN,'Deleted':RED,'Unchanged':BLUE,'Current only':CYAN}.get(k,(255,110,193))

def middle(a,b):
    return tuple((a[i]+b[i])*.5 for i in range(3))

def diff(a,b):
    return tuple(a[i]-b[i] for i in range(3))

def dot(a,b):
    return sum(x*y for x,y in zip(a,b))

def load_model(view,group):
    view.Children.Clear()
    node=ModelVisual3D()
    node.Content=group
    view.Children.Add(node)

def lit():
    g=Model3DGroup()
    g.Children.Add(AmbientLight(Color.FromRgb(178,178,178)))
    g.Children.Add(DirectionalLight(Color.FromRgb(100,100,100),Vector3D(-1,1,-2)))
    return g

def add_mesh(group,points,indices,key):
    if not indices:return
    rgb,opacity=key
    g=MeshGeometry3D()
    g.Positions=Point3DCollection(points)
    g.TriangleIndices=Int32Collection(Array[Int32](indices))
    mat=DiffuseMaterial(SolidColorBrush(Color.FromArgb(opacity,*rgb)))
    obj=GeometryModel3D(g,mat)
    obj.BackMaterial=mat
    obj.Freeze()
    group.Children.Add(obj)

class Overview(object):
    def __init__(self,w,api,tracker):
        from System.Windows.Controls import TextBlock
        self.w,self.api,self.tracker=w,api,tracker
        self.mode=0
        self.version=0
        self.work=None
        self.closed=False
        self.drag=None
        self.cache={}
        self.cache_size=0
        self.picks=[]
        self.ax=-.88
        self.el=.54
        self.span=1.
        self.zoom=1.
        self.pan=[0.,0.]
        self.root=XamlReader.Parse(LAYOUT)
        self.root.Visibility=Visibility.Collapsed
        self.ui=self.root.FindName
        self.stage=self.ui('stage')
        self.scale=1.
        self.origin=[0.,0.,0.]
        self.pin_span=1.
        self.cam=OrthographicCamera()
        for key in ('geometry','pins'):self.ui(key).Camera=self.cam
        if tracker:
            Grid.SetRow(self.root,1)
            Grid.SetRowSpan(self.root,2)
            w.previewCard.Children.Add(self.root)
            legend=[('Previous / deleted',RED),('Added',GREEN),('Moved',PURPLE),('Size',YELLOW),('Modified',(255,110,193)),('Current only',CYAN),('Unchanged',BLUE),('Assembly',ORANGE)]
        else:
            parent=w.pnl_left.Parent
            Grid.SetColumnSpan(self.root,5)
            parent.Children.Insert(1,self.root)
            legend=[('Set A',ORANGE),('Set B',BLUE),('Active',RED),('Reviewed',PURPLE),('Resolved',GREEN),('Ignored',GREY)]
        for label,color in legend:
            t=TextBlock()
            t.Text=u'\u25cf '+label
            t.Foreground=SolidColorBrush(Color.FromRgb(*color))
            t.Margin=Thickness(6,1,6,1)
            self.ui('legend').Children.Add(t)
        for name in ('fit','iso','top'):
            b=self.ui(name)
            b.Style=w.FindResource('Tab')
            b.Click+=self.reset_camera
        self.ui('markers').Click+=self.toggle
        self.ui('context').Click+=self.toggle
        self.stage.MouseDown+=self.down
        self.stage.MouseMove+=self.move
        self.stage.MouseUp+=self.up
        self.stage.MouseWheel+=self.wheel
        self.stage.LostMouseCapture+=self.lost
        self.stage.SizeChanged+=self.camera
        self.timer=DispatcherTimer()
        self.timer.Tick+=self.tick
        self.buttons=[w.ovSelected,w.ovFiltered,w.ovAll]
        for b in self.buttons:b.Click+=self.switch
        w.Closed+=self.close
        self.paint()

    def paint(self):
        for i,b in enumerate(self.buttons):
            b.Opacity=1. if self.mode==i else .64
            b.Content=(u'\u25cf ' if self.mode==i else '')+['Selected','Filtered','All'][i]

    def close(self,*args):
        self.closed=True
        self.invalidate()
        self.cache.clear()

    def invalidate(self):
        self.timer.Stop()
        self.version+=1
        self.work=None
        self.drag=None
        self.parts={}
        self.main=self.host=self.group=None
        self.picks=[]
        self.ui('geometry').Children.Clear()
        self.ui('pins').Children.Clear()

    def switch(self,s,e):
        self.set_mode(self.buttons.index(s))

    def set_mode(self,n):
        if n==self.mode:return
        self.mode=n
        self.paint()
        self.root.Visibility=Visibility.Visible if n else Visibility.Collapsed
        if not self.tracker:
            self.w.vp_host.Visibility=Visibility.Hidden if n else Visibility.Visible
        self.refresh()

    def refresh(self,new_test=False):
        if new_test:
            self.cache.clear()
            self.cache_size=0
        self.invalidate()
        if not self.mode or self.closed:return
        self.layout()
        self.ui('info').Text='Preparing overview...'
        self.schedule(180)

    def layout(self):
        if not self.tracker:
            w=self.w
            self.root.Margin=Thickness(330 if w.pnl_left.Visibility==Visibility.Visible else 8,43,
                450 if w.pnl_right.Visibility==Visibility.Visible else 8,8)

    def schedule(self,ms):
        self.timer.Interval=TimeSpan.FromMilliseconds(ms)
        self.timer.Start()

    def tick(self,*args):
        self.timer.Stop()
        if self.closed or not self.mode:return
        if self.drag:
            self.schedule(50)
            return
        try:
            if self.work is None:
                w=self.w
                if self.tracker:
                    rows=list(w.shown if self.mode==1 else w.rows)
                else:rows=list(w.visible_clashes if self.mode==1 else w.clashes)
                if not rows:
                    self.ui('info').Text='No results in this scope. Check filters or run the test.'
                    return
                self.work=self.build(rows)
            token=self.version
            if self.tracker:self.w.bridge.post(self.slice,(token,))
            else:self.w.runner.post(self.api['once'](lambda:self.slice(self.w,token)))
        except Exception as ex:self.fail(ex)

    def fail(self,ex):
        self.work=None
        self.ui('info').Text=u'Overview unavailable. '+unicode(ex)

    def slice(self,w,token):
        if token!=self.version or self.closed:return
        try:
            if not self.tracker and (not self.api['doc_ok']() or self.api['revit'].doc!=self.api['doc']):
                raise ValueError('Activate the original project.')
            started=time.time()
            while time.time()-started<.024:
                next(self.work)
            self.schedule(12)
        except StopIteration:self.work=None
        except Exception as ex:self.fail(ex)

    def cached(self,key,read):
        if self.ntri>=LIMIT:return None
        if key in self.cache:return self.cache[key]
        try:shape=read()
        except Exception:return None
        if shape and self.cache_size+len(shape[1])<=3*LIMIT:
            self.cache[key]=shape
            self.cache_size+=len(shape[1])
        return shape

    def clash_shape(self,ref):
        api=self.api
        entry=api['fetch_entry'](ref)
        if entry is None:return
        solids=api['get_solids'](entry,api['_OPTS_FINE'])
        vx,ix=[],[]
        try:
            for solid,lo,hi,own in solids:
                api['tri_solid'](solid,.18,vx,ix,18000)
        finally:api['release'](solids)
        if ix:return (list(zip(vx[::3],vx[1::3],vx[2::3])),ix)

    def tracker_shape(self,r,old):
        rec=r['old' if old else 'new']
        shape=rec.get('mesh')
        if shape:return shape
        pipe=self.api['ba_compare3d'].pipe_mesh
        if not old:
            route=self.w.pipeRoutes.get((r.get('_linkId'),r['uid']))
            if route:return pipe(route[2],route[3])
            return self.api['api'].current_surface(self.w.doc,r)
        if rec.get('ends') and rec.get('params',{}).get('pipe_diameter'):
            return pipe(rec['ends'],rec['params']['pipe_diameter']*.5)

    def put(self,shape,rgb,alpha=255,marker=False):
        if not shape or not shape[1]:return False
        pts,ix=shape
        if not marker:
            if self.ntri+len(ix)//3>LIMIT:return False
            self.ntri+=len(ix)//3
        key=(rgb,alpha)
        if key not in self.parts:self.parts[key]=(List[Point3D](),[])
        points,indices=self.parts[key]
        base=points.Count
        for p in pts:
            points.Add(Point3D(p[0]-self.origin[0],p[1]-self.origin[1],p[2]-self.origin[2]))
        indices.extend(base+i for i in ix)
        if len(indices)>=24000:self.flush(key)
        return True

    def flush(self,key):
        points,indices=self.parts.pop(key)
        add_mesh(self.group,points,indices,key)

    def finish(self):
        for k in sorted(self.parts.keys(),key=lambda k:-k[1]):self.flush(k)
        self.group.Freeze()
        return self.group

    def pin(self,r):
        if self.tracker:
            p=r['new'] or r['old']
            return p['center'],change_color(r['kind'])
        return middle(r.mn,r.mx),{'Ignored':GREY,'Resolved':GREEN,'Reviewed':PURPLE}.get(r.Status,RED)

    def make_pins(self,rows):
        self.group=lit()
        self.pin_span=self.span
        self.picks=[]
        # A second viewport keeps the markers selectable through opaque walls.
        radius=self.span*.010
        for j,r in enumerate(rows):
            p,rgb=self.pin(r)
            self.picks.append((diff(p,self.origin),r))
            self.put(([[p[i]+radius*a[i] for i in range(3)] for a in PINS],FACES),rgb,255,True)
            if self.tracker and 'Moved' in r['kind'] and r['old'] and r['new']:
                a=r['old'].get('point') or r['old']['center']
                b=r['new'].get('point') or r['new']['center']
                vec=diff(b,a)
                size=math.sqrt(dot(vec,vec))
                if size>1.e-5:
                    shaft=self.api['ba_compare3d'].pipe_mesh([a,b],min(size*.033,radius*.12))
                    if shaft:
                        vs,fs=shaft
                        end=len(vs)
                        vs.append(b)
                        for i in range(10):
                            vs.append([b[k]+(vs[i][k]-a[k])*3-vec[k]*.22 for k in range(3)])
                            fs.extend([end,end+1+i,end+1+(i+1)%10])
                        self.put(shaft,PURPLE,255,True)
            if j%100==0:yield
        load_model(self.ui('pins'),self.finish())

    def build(self,rows):
        self.group=lit()
        self.parts={}
        self.ntri=0
        w=self.w
        pts=[]
        for r in rows:
            if self.tracker:
                for p in (r['new'],r['old']):
                    if p:pts.extend([p['lo'],p['hi']])
            else:pts.extend([r.mn,r.mx])
        lo,hi=[[op(p[i] for p in pts) for i in range(3)] for op in (min,max)]
        self.origin=middle(lo,hi)
        self.span=max(1000. if self.tracker else 4.,math.sqrt(dot(diff(hi,lo),diff(hi,lo))))
        self.pin_span=self.span
        self.zoom=1.
        self.pan=[0.,0.]
        self.camera()
        for step in self.make_pins(rows):yield
        self.group=lit()
        missing=0
        seen=set()
        panels=set()
        for j,r in enumerate(rows):
            if j%12==0:self.ui('info').Text='Loading geometry   {} / {}'.format(j+1,len(rows))
            if self.tracker:
                panels.update(r['impact'])
                for old in (False,True):
                    rec=r['old' if old else 'new']
                    if not rec:continue
                    if old and r['new'] and rec['lo']==r['new']['lo'] and rec['hi']==r['new']['hi']:continue
                    key=(r.get('_linkId'),r['uid'],old)
                    shape=self.cached(key,lambda:self.tracker_shape(r,old))
                    if not self.put(shape,RED if old else change_color(r['kind']),112 if old and r['new'] else 255):
                        missing+=1
                    yield
            else:
                for uid,ref,color in ((r.uidA,r.refA,ORANGE),(r.uidB,r.refB,BLUE)):
                    if uid in seen:continue
                    seen.add(uid)
                    shape=self.cached(uid,lambda:self.clash_shape(ref))
                    if not self.put(shape,color):missing+=1
                    yield
        if self.tracker:
            for label in panels:
                try:
                    shapes,skipped=self.api['api'].assembly_shapes(w.doc,[label])
                    for shape in shapes:
                        if not self.put(shape,ORANGE,96):missing+=1
                    missing+=skipped
                except Exception:missing+=1
                yield
        self.main=self.finish()
        b=self.main.Bounds
        if not b.IsEmpty:
            far=[max(abs(start),abs(start+size)) for start,size in ((b.X,b.SizeX),(b.Y,b.SizeY),(b.Z,b.SizeZ))]
            self.span=max(self.span,2*math.sqrt(dot(far,far)))
            self.camera()
            if self.span>self.pin_span*1.25:
                for step in self.make_pins(rows):yield
        self.group=lit()
        if self.tracker:
            ids=set(label.rsplit('[',1)[-1][:-1] for label in panels)
            for j,(aid,limits) in enumerate(w.preview.host_bounds or []):
                if len(limits)>2 and limits[2] and aid not in ids:
                    self.put(limits[2],GREY,35)
                if j%20==0:yield
        elif w.viewer.ghost_model is not None:
            self.group.Children.Add(w.viewer.ghost_model)
        self.host=self.finish()
        self.host_origin=list(w.viewer.origin) if not self.tracker else list(self.origin)
        self.display()
        self.ui('info').Text=u'{} results  ·  Click marker to inspect  ·  Drag to orbit  ·  Right drag to pan'.format(len(rows))
        if missing:self.ui('info').Text+=u'  ·  {} shapes unavailable or over limit'.format(missing)

    def display(self):
        from System.Windows.Media.Media3D import TranslateTransform3D
        g=Model3DGroup()
        g.Children.Add(self.main)
        if self.ui('context').IsChecked:
            host=Model3DGroup()
            host.Children.Add(self.host)
            host.Transform=TranslateTransform3D(*diff(self.host_origin,self.origin))
            g.Children.Add(host)
        load_model(self.ui('geometry'),g)

    def toggle(self,*args):
        self.ui('pins').Visibility=Visibility.Visible if self.ui('markers').IsChecked else Visibility.Collapsed
        if self.work is None and self.picks and self.main is not None and self.host is not None:self.display()

    def reset_camera(self,s,e):
        if s==self.ui('iso'):self.ax,self.el=-.88,.54
        if s==self.ui('top'):self.ax,self.el=-math.pi/2,math.pi/2
        self.zoom=1.
        self.pan=[0.,0.]
        self.camera()

    def camera(self,*args):
        width,height=self.stage.ActualWidth,self.stage.ActualHeight
        if not self.mode or min(width,height)<1:return
        a,b=self.ax,self.el
        ca,sa,cb,sb=math.cos(a),math.sin(a),math.cos(b),math.sin(b)
        n=(ca*cb,sa*cb,sb)
        self.right=(-sa,ca,0.)
        self.updir=(-ca*sb,-sa*sb,cb)
        self.scale=self.span*1.12*self.zoom/min(width,height)
        self.cam.Width=width*self.scale
        d=self.span*100.
        self.cam.NearPlaneDistance=.01
        self.cam.FarPlaneDistance=d*2
        self.cam.Position=Point3D(*[d*n[i]+self.right[i]*self.pan[0]+self.updir[i]*self.pan[1] for i in range(3)])
        self.cam.LookDirection=Vector3D(*[-x for x in n])
        self.cam.UpDirection=Vector3D(*self.updir)

    def down(self,s,e):
        p=e.GetPosition(s)
        self.drag=(p.X,p.Y,self.ax,self.el,list(self.pan),e.ChangedButton==MouseButton.Left)
        s.CaptureMouse()
        e.Handled=True

    def lost(self,*args):
        self.drag=None

    def move(self,s,e):
        if not self.drag:return
        x,y,a,b,pan,orbit=self.drag
        p=e.GetPosition(s)
        dx,dy=p.X-x,p.Y-y
        if dx*dx+dy*dy<9:return
        if orbit:
            self.ax=a-dx*.007
            self.el=max(-1.5707,min(1.5707,b+dy*.007))
        else:self.pan=[pan[0]-dx*self.scale,pan[1]+dy*self.scale]
        self.camera()

    def wheel(self,s,e):
        p=e.GetPosition(s)
        prev=self.scale
        self.zoom=max(.015,min(30.,self.zoom*math.pow(.86,e.Delta/120.)))
        self.camera()
        self.pan[0]+=(p.X-s.ActualWidth*.5)*(prev-self.scale)
        self.pan[1]+=(s.ActualHeight*.5-p.Y)*(prev-self.scale)
        self.camera()
        e.Handled=True

    def hits(self,x,y):
        if not self.ui('markers').IsChecked:return []
        radius=max(9.,self.pin_span*.010/self.scale)
        matches=[]
        for i,(p,r) in enumerate(self.picks):
            dx=(dot(p,self.right)-self.pan[0])/self.scale+self.stage.ActualWidth*.5-x
            dy=self.stage.ActualHeight*.5-(dot(p,self.updir)-self.pan[1])/self.scale-y
            dist=dx*dx+dy*dy
            if dist<=radius*radius:matches.append((dist,i,r))
        return [t[2] for t in sorted(matches)]

    def up(self,s,e):
        if not self.drag:return
        x,y,a,b,pan,orbit=self.drag
        self.drag=None
        s.ReleaseMouseCapture()
        p=e.GetPosition(s)
        if not orbit or (p.X-x)**2+(p.Y-y)**2>=9:return
        hits=self.hits(p.X,p.Y)
        if len(hits)==1:self.inspect(hits[0])
        elif hits:
            menu=ContextMenu()
            menu.MaxHeight=380
            for r in hits:
                item=MenuItem()
                if self.tracker:
                    rec=r['new'] or r['old']
                    item.Header=u"{}  #{}  {}  /  {}".format(r['kind'],rec['id'],rec['family'],r['link'].split('.rvt')[0])
                else:item.Header=u"{}  {}  /  {}  +  {}".format(r.Id,r.Title,r.IdA,r.IdB)
                item.Click+=lambda sender,event,row=r:self.inspect(row)
                menu.Items.Add(item)
            menu.PlacementTarget=s
            menu.IsOpen=True

    def inspect(self,r):
        try:
            w=self.w
            if self.tracker:
                if not any(x is r for x in w.shown):
                    w.kind.SelectedIndex=0
                    w.reviewFilter.SelectedIndex=0
                    w.search.Clear()
                    w.impactOnly.IsChecked=False
                    w.filter_rows()
                idx=next(i for i,x in enumerate(w.shown) if x is r)
                w.results.SelectedIndex=idx
                w.results.ScrollIntoView(w.results.Items[idx])
                w.reviewCard.Visibility=Visibility.Visible
            else:
                if r not in w.visible_clashes:
                    w._refreshing_results=True
                    try:
                        w.cb_filter.SelectedIndex=0
                        w.tb_result_search.Clear()
                        w._group_key=None
                    finally:w._refreshing_results=False
                    w.refresh_grid()
                w.dg.SelectedItem=r
                w.dg.ScrollIntoView(r)
                if w.pnl_right.Visibility!=Visibility.Visible:w.tab_right_click(None,None)
            self.set_mode(0)
        except Exception as ex:self.fail(ex)

