# -*- coding: utf-8 -*-
"""Interactive comparison of saved and live host-coordinate opening surfaces."""
import math
import clr
clr.AddReference('WindowsBase')
clr.AddReference('PresentationFramework')
clr.AddReference('PresentationCore')
from System import Array, Int32
from System.Windows import Visibility, Point
from System.Windows.Input import MouseButton, MouseButtonState, Keyboard, ModifierKeys
from System.Windows.Media import Color, SolidColorBrush, Int32Collection, DoubleCollection
from System.Windows.Media.Media3D import (Point3D,Vector3D,MeshGeometry3D,GeometryModel3D,
    DiffuseMaterial,ModelVisual3D,PerspectiveCamera,OrthographicCamera,Model3DGroup,AmbientLight,DirectionalLight)
from System.Windows.Shapes import Line

from System.Windows.Media.Media3D import TranslateTransform3D
from System import TimeSpan
from System.Windows.Media import TranslateTransform
from System.Windows import FontWeights, HorizontalAlignment, VerticalAlignment, Size, Rect, Thickness
from System.Windows.Controls import Canvas, Border, TextBlock
from System.Windows.Media import Color as WColor, VisualBrush, VisualTreeHelper, PointCollection, LinearGradientBrush
from System.Windows.Media.Media3D import Point3DCollection, RayMeshGeometry3DHitTestResult
from System.Windows.Threading import DispatcherTimer

def _clip_poly(poly, ax, val, keep_ge):
    out = []
    n = len(poly)
    for i in range(n):
        a = poly[i]
        b = poly[(i + 1) % n]
        ina = (a[ax] >= val) if keep_ge else (a[ax] <= val)
        inb = (b[ax] >= val) if keep_ge else (b[ax] <= val)
        if ina:
            out.append(a)
        if ina != inb:
            d = b[ax] - a[ax]
            t = (val - a[ax]) / d if d != 0 else 0.0
            out.append((a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]),
                        a[2] + t * (b[2] - a[2])))
    return out


def clipped(shape,limits):
    points,indices=shape
    lo,hi=limits
    masks=[]
    for p in points:
        mask=0
        for j in range(3):
            if p[j]<lo[j]:mask|=1<<(2*j)
            elif p[j]>hi[j]:mask|=2<<(2*j)
        masks.append(mask)
    if not any(masks):return shape
    out,ids=[],[]
    for i in range(0,len(indices),3):
        a,b,c=indices[i:i+3]
        if masks[a]&masks[b]&masks[c]:continue
        planes=masks[a]|masks[b]|masks[c]
        poly=[points[a],points[b],points[c]]
        if planes:
            for n in range(6):
                if planes & (1<<n):
                    poly=_clip_poly(poly,n//2,limits[n%2][n//2],n%2==0)
                    if len(poly)<3:break
        if len(poly)<3:continue
        base=len(out)
        out.extend(poly)
        for j in range(1,len(poly)-1):
            ids.extend([base,base+j,base+j+1])
    return (out,ids) if ids else None

def box(r):
    pts=[[r['hi' if n & (1<<i) else 'lo'][i] for i in range(3)] for n in range(8)]
    idx=[]
    for a,b,c,d in ((0,2,3,1),(4,5,7,6),(0,1,5,4),(2,6,7,3),(0,4,6,2),(1,3,7,5)):
        idx.extend([a,b,c,a,c,d])
    return pts,idx

def brush(rgb,opacity):
    return SolidColorBrush(Color.FromArgb(opacity,*rgb))

def colour(kind):
    return {'Added':(41,226,140),'Deleted':(255,76,92),'Unchanged':(52,145,255),'Current only':(35,225,220)}.get(kind,(235,100,255))

def pipe_mesh(points,radius):
    verts,faces=[],[]
    for a,b in zip(points,points[1:]):
        axis=Vector3D(*[b[i]-a[i] for i in range(3)])
        if axis.Length<.001:continue
        axis.Normalize()
        u=Vector3D.CrossProduct(axis,Vector3D(0,0,1) if abs(axis.Z)<.95 else Vector3D(1,0,0))
        u.Normalize()
        v=Vector3D.CrossProduct(axis,u)
        start=len(verts)
        for end in (a,b):
            for k in range(10):
                t=k*math.pi/5.
                dx,dy=radius*math.cos(t),radius*math.sin(t)
                verts.append([end[0]+dx*u.X+dy*v.X,end[1]+dx*u.Y+dy*v.Y,end[2]+dx*u.Z+dy*v.Z])
        for k in range(10):
            i=start+k
            j=start+(k+1)%10
            faces.extend((i,j,j+10,i,j+10,i+10))
            if 0<k<9:faces.extend((start,j,i,start+10,i+10,j+10))
    return (verts,faces) if faces else None

def model(shape,origin,rgb,alpha):
    mesh=MeshGeometry3D()
    for p in shape[0]:
        mesh.Positions.Add(Point3D(*[p[i]-origin[i] for i in range(3)]))
    mesh.TriangleIndices=Int32Collection(Array[Int32](shape[1]))
    mat=DiffuseMaterial(brush(rgb,alpha))
    gm=GeometryModel3D(mesh,mat)
    gm.BackMaterial=mat
    gm.Freeze()
    return gm

def safe_view(fn):
    def handler(self,*args):
        try:
            return fn(self,*args)
        except Exception as ex:
            if getattr(self,'offscreen',False):raise
            self.w.viewNote.Text=u'Preview unavailable. '+unicode(ex)
    return handler

class Comparison(object):
    offscreen=False
    def __init__(self,w,api):
        self.w,self.api=w,api
        self.cache={}
        self.drag=None
        self.row=None
        self.cam=PerspectiveCamera()
        self.cam.FieldOfView=45.0
        self.cam.NearPlaneDistance=0.1
        self.v=ModelVisual3D()
        w.viewport.Camera=self.cam
        w.viewport.Children.Add(self.v)
        self.ctrl=(w.showOld,w.showNew,w.showPanel)
        for cb in self.ctrl:
            cb.Click+=self.visible
        w.viewHost.MouseDown+=self.down
        w.viewHost.MouseMove+=self.move
        w.viewHost.MouseUp+=self.up
        w.viewHost.LostMouseCapture+=self.lost
        w.viewHost.MouseWheel+=self.wheel
        w.viewHost.SizeChanged+=self.resize
        for btn in (w.fitOpen,w.fitWall,w.isoView,w.frontView,w.topView):
            btn.Click+=self.preset
        self.clear_scene()
        w.ghostHost.Click+=self.context_changed
        w.ghostLinks.Click+=self.context_changed
        w.fitContext.Click+=self.fit_context
        self.setup_navigation()
        self.clear()

    def clear_scene(self):
        self.host_bounds=None
        self.context=[]
        self.scene_models={}
        self.tubes={}
        self.route_batches={}
        self.world=None

    def update_context(self):
        if self.offscreen or not self.row:return
        if self.w.ghostHost.IsChecked and self.host_bounds is None:
            self.host_bounds,_=self.api.ghost_host(self.w.doc)
        self.context=[]
        excluded=set(label.rsplit('[',1)[-1][:-1] for label in self.row['impact'])
        if self.w.ghostHost.IsChecked:
            for aid,limits in self.host_bounds:
                if aid not in excluded:
                    self.context.append((limits[0],limits[1],(164,178,201),36,limits[2] if len(limits)>2 else None))
        routes=self.w.pipeRoutes
        if self.w.ghostLinks.IsChecked and routes:
            kinds=dict(((r.get('_linkId'),r['uid']),r['kind']) for r in self.w.rows+self.w.same)
            for key,(lo,hi,pts,radius) in routes.items():
                if key not in kinds or key==(self.row.get('_linkId'),self.row['uid']):continue
                if key not in self.tubes:self.tubes[key]=pipe_mesh(pts,radius)
                if self.tubes[key]:
                    self.context.append((lo,hi,colour(kinds[key]),250,self.tubes[key]))
        if self.w.ghostLinks.IsChecked:
            for r in self.w.rows+self.w.same:
                if r is self.row or (r.get('_linkId'),r['uid']) in routes:continue
                rec=r['new'] or r['old']
                self.context.append((rec['lo'],rec['hi'],colour(r['kind']),60 if r['kind']=='Unchanged' else 115,rec.get('mesh')))
        self.world=None
        if self.context:
            self.world=[[fn(rec[k][i] for rec in self.context) for i in range(3)]
                        for k,fn in ((0,min),(1,max))]
            self.extent=max(self.extent,max(abs(p[i]-self.origin[i]) for p in self.world for i in range(3)))

    def background(self,on):
        if self.offscreen or not self.context:return []
        layers={}
        ready=Model3DGroup()
        # Batch routes by colour so orbiting doesn't submit one model per pipe.
        routes={}
        for lo,hi,rgb,alpha,shape in sorted(self.context,key=lambda item:-item[3]):
            if alpha==250 and not on:
                routes.setdefault(rgb,[]).append(shape)
                continue
            inside=not on or all(self.limits[0][i]<=lo[i] and hi[i]<=self.limits[1][i] for i in range(3))
            if on:
                if any(lo[i]>self.limits[1][i] or hi[i]<self.limits[0][i] for i in range(3)):continue
                lo=[max(lo[i],self.limits[0][i]) for i in range(3)]
                hi=[min(hi[i],self.limits[1][i]) for i in range(3)]
            if shape:
                if inside:
                    key=(id(shape),rgb,alpha)
                    if key not in self.scene_models:
                        self.scene_models[key]=model(shape,[0.,0.,0.],rgb,alpha)
                    ready.Children.Add(self.scene_models[key])
                    continue
                part=clipped(shape,self.limits)
                if not part:continue
                corners,faces=part
            else:
                corners,faces=box(dict(lo=lo,hi=hi))
            pts,idx=layers.setdefault((rgb,alpha),([],[]))
            base=len(pts)
            pts.extend(corners)
            idx.extend(base+q for q in faces)
        for rgb,shapes in routes.items():
            stamp=tuple(id(shape) for shape in shapes)
            if rgb not in self.route_batches or self.route_batches[rgb][0]!=stamp:
                pts,idx=[],[]
                for corners,faces in shapes:
                    base=len(pts)
                    pts.extend(corners)
                    idx.extend(base+q for q in faces)
                self.route_batches[rgb]=(stamp,model((pts,idx),[0.,0.,0.],rgb,255))
            ready.Children.Insert(0,self.route_batches[rgb][1])
        ready.Transform=TranslateTransform3D(*[-a for a in self.origin])
        ready.Freeze()
        return [ready]+[model(layers[key],self.origin,key[0],key[1]) for key in sorted(layers,key=lambda x:x[1])]

    @safe_view
    def context_changed(self,s,e):
        if not self.row:return
        self.update_context()
        self.rebuild()

    @safe_view
    def fit_context(self,s,e):
        if not self.row:return
        if self.w.sectionOn.IsChecked:
            self.w.sectionOn.IsChecked=False
            self.switch_box(self.w.sectionOn,None)
        self.fit(True,False,True)

    def setup_navigation(self):
        w=self.w
        self.cube_host=w.cubeHost
        self.cube_vp=w.cubeVP
        self._build_cube()
        self.compass=[w.navN,w.navE,w.navS,w.navW]
        for button in self.compass:
            Canvas.SetLeft(button,0.)
            Canvas.SetTop(button,0.)
            button.RenderTransform=TranslateTransform()
        for button in self.compass+[w.cubeHome,w.cubeLeft,w.cubeRight]:
            button.Click+=self.navigate
        self.cube_host.MouseDown+=self.cube_down
        self.cube_host.MouseMove+=self.cube_move
        self.cube_host.MouseUp+=self.cube_up
        self.cube_host.MouseLeave+=self.cube_leave
        self.cube_host.LostMouseCapture+=self.cube_lost
        self.handles=[getattr(w,'handle'+str(i)) for i in range(6)]
        for handle in self.handles:
            handle.MouseLeftButtonDown+=self.start_box
        self.boxdrag=None
        self.pending=False
        self.timer=DispatcherTimer()
        self.timer.Interval=TimeSpan.FromMilliseconds(95)
        self.timer.Tick+=self.flush_box
        w.sectionOn.Click+=self.switch_box
        w.gripsOn.Click+=self.switch_box
        w.fitBox.Click+=self.switch_box
        w.resetBox.Click+=self.switch_box
        w.Closed+=self.stop_box

    @safe_view
    def navigate(self,s,e):
        if not self.row:return
        if s==self.w.cubeHome:
            self.az,self.el=self.front+0.48,0.32
            self.fit(False,bool(self.w.sectionOn.IsChecked))
            return
        if s in self.compass:
            self.az,self.el=math.radians(float(s.Tag)),0.
        else:
            self.az+=math.pi*.5*(-1 if s==self.w.cubeLeft else 1)
        self.apply()

    @safe_view
    def cube_lost(self,*args):
        self.cube_drag=None

    @safe_view
    def stop_box(self,*args):
        self.timer.Stop()
        self.pending=False
        self.boxdrag=None
        self.w.boxValue.Visibility=Visibility.Collapsed

    def defaults(self):
        return [[fn(p[i] for p in self.focus)+pad for i in range(3)]
                for fn,pad in ((min,-250.),(max,250.))]

    def box_ui(self):
        w=self.w
        active=self.row is not None
        enabled=active and bool(w.sectionOn.IsChecked)
        w.sectionOn.IsEnabled=active
        w.fitBox.IsEnabled=w.resetBox.IsEnabled=w.gripsOn.IsEnabled=enabled
        w.boxLayer.Visibility=Visibility.Visible if enabled and w.gripsOn.IsChecked else Visibility.Collapsed
        w.navigator.Visibility=Visibility.Visible if active else Visibility.Collapsed

    @safe_view
    def switch_box(self,s,e):
        if not self.row:return
        if s==self.w.resetBox:self.limits=self.defaults()
        self.row['_box']=self.limits
        self.row['_clip']=bool(self.w.sectionOn.IsChecked)
        self.box_ui()
        if s==self.w.sectionOn or s==self.w.resetBox:self.rebuild()
        if self.w.sectionOn.IsChecked and (s!=self.w.gripsOn or self.w.gripsOn.IsChecked):
            self.fit(False,True)
        elif not self.w.sectionOn.IsChecked:
            self.fit(False)

    def rebuild(self):
        self.items=[[],[],[]]
        on=self.w.sectionOn.IsChecked
        for i,group in enumerate(self.raw):
            for shape,color,opacity in group:
                part=clipped(shape,self.limits) if on else shape
                if part:self.items[i].append(model(part,self.origin,color,opacity))
        self.background_models=self.background(on)
        self.visible()

    def draw_box(self):
        pts=box(dict(lo=self.limits[0],hi=self.limits[1]))[0]
        for n in range(8):
            for bit in (1,2,4):
                if n&bit:continue
                edge=Line()
                edge.Stroke=brush((133,206,255),210)
                edge.StrokeThickness=1.1
                self.w.overlay.Children.Add(edge)
                self.lines.append((edge,pts[n],pts[n|bit]))

    def face(self,n,project,screen,d):
        low,high=self.limits
        p=[(low[i]+high[i])*.5 for i in range(3)]
        axis=n//2
        sign=1. if n%2 else -1.
        p[axis]=self.limits[n%2][axis]
        q=project(p)
        x,y=screen(q)
        if q[2]<=self.cam.NearPlaneDistance:return -100.,-100.,0.,-sign
        k=sign*self.dist/q[2]
        dx=k*(self.right[axis]+q[0]*d[axis]/q[2])
        dy=k*(-self.updir[axis]+q[1]*d[axis]/q[2])
        if math.hypot(dx,dy)<.16:
            # End-on faces have no visible travel. Separate the two handles.
            x+=sign*21.
            dx,dy=0.,-sign
        return x,y,dx,dy

    def place_handles(self,project,screen,d):
        used=[]
        self.projections=[]
        for i,h in enumerate(self.handles):
            x,y,dx,dy=self.face(i,project,screen,d)
            self.projections.append((dx,dy))
            angle=math.atan2(dy,dx)
            for step in range(6):
                if all(math.hypot(x-a,y-b)>=31 for a,b in used):break
                x+=32*math.cos(angle)
                y+=32*math.sin(angle)
            used.append((x,y))
            h.RenderTransform.Angle=math.degrees(angle)
            Canvas.SetLeft(h,x-15.)
            Canvas.SetTop(h,y-15.)

    @safe_view
    def start_box(self,s,e):
        e.Handled=True
        if not self.row or self.drag or self.boxdrag:return
        n=int(s.Tag)
        dx,dy=self.projections[n]
        host=self.w.viewHost
        if host.CaptureMouse():
            self.boxdrag=(n,e.GetPosition(host),dx,dy,self.scale,self.limits[n%2][n//2])

    def move_box(self,p):
        n,start,dx,dy,scale,base=self.boxdrag
        axis=n//2
        sign=1. if n%2 else -1.
        diff=((p.X-start.X)*dx+(p.Y-start.Y)*dy)/(scale*(dx*dx+dy*dy))
        val=base+sign*round(diff)
        other=self.limits[1-n%2][axis]
        val=max(val,other+1.) if n%2 else min(val,other-1.)
        self.limits[n%2][axis]=val
        label=self.w.boxValue
        label.Text=u'{}   {:+.0f} mm    |    {:.0f} mm wide'.format(('-X','+X','-Y','+Y','-Z','+Z')[n],sign*(val-base),abs(val-other))
        label.Visibility=Visibility.Visible
        Canvas.SetLeft(label,max(0,min(p.X+16,self.w.viewHost.ActualWidth-215)))
        Canvas.SetTop(label,max(0,p.Y-34))
        self.pending=True
        if not self.timer.IsEnabled:self.timer.Start()

    @safe_view
    def flush_box(self,*args):
        self.timer.Stop()
        if self.pending and self.row:
            self.pending=False
            self.rebuild()

    def finish_box(self):
        self.boxdrag=None
        self.w.boxValue.Visibility=Visibility.Collapsed
        self.flush_box()

    CUBE_FACES = (
        # label, centre, right, up, (azimuth, elevation) of the view it selects
        (u'FRONT',  (0, -1, 0), (1, 0, 0), (0, 0, 1), (-90.0, 0.0)),
        (u'BACK',   (0, 1, 0), (-1, 0, 0), (0, 0, 1), (90.0, 0.0)),
        (u'RIGHT',  (1, 0, 0), (0, 1, 0), (0, 0, 1), (0.0, 0.0)),
        (u'LEFT',   (-1, 0, 0), (0, -1, 0), (0, 0, 1), (180.0, 0.0)),
        (u'TOP',    (0, 0, 1), (1, 0, 0), (0, 1, 0), (-90.0, 89.0)),
        (u'BOTTOM', (0, 0, -1), (1, 0, 0), (0, -1, 0), (-90.0, -89.0)),
    )

    def _face_material(self, label, hot):
        bd = Border()
        bd.Width = 128
        bd.Height = 128
        bd.BorderThickness = Thickness(2)
        if hot:
            bd.Background = LinearGradientBrush(WColor.FromRgb(125, 211, 255), WColor.FromRgb(55, 152, 217), 90.0)
            bd.BorderBrush = SolidColorBrush(WColor.FromRgb(45, 119, 168))
        else:
            bd.Background = LinearGradientBrush(WColor.FromRgb(242, 246, 250), WColor.FromRgb(193, 205, 219), 90.0)
            bd.BorderBrush = SolidColorBrush(WColor.FromRgb(112, 129, 149))
        tb = TextBlock()
        tb.Text = label
        tb.FontSize = 22
        tb.FontWeight = FontWeights.SemiBold
        tb.Foreground = SolidColorBrush(WColor.FromRgb(35, 49, 67))
        tb.HorizontalAlignment = HorizontalAlignment.Center
        tb.VerticalAlignment = VerticalAlignment.Center
        bd.Child = tb
        bd.Measure(Size(128, 128))
        bd.Arrange(Rect(0, 0, 128, 128))
        return DiffuseMaterial(VisualBrush(bd))

    def _build_cube(self):
        self.cube_faces = []            # (GeometryModel3D, normal material, hot material, view)
        self.cube_drag = None
        self.cube_hot = None
        grp = Model3DGroup()
        grp.Children.Add(AmbientLight(WColor.FromRgb(210, 210, 210)))
        grp.Children.Add(DirectionalLight(WColor.FromRgb(60, 60, 60), Vector3D(-0.5, -0.7, -0.6)))
        for label, c, r, u, view in self.CUBE_FACES:
            pts = Point3DCollection()
            for sr_, su_ in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                pts.Add(Point3D(c[0] * 0.5 + (r[0] * sr_ + u[0] * su_) * 0.5,
                                c[1] * 0.5 + (r[1] * sr_ + u[1] * su_) * 0.5,
                                c[2] * 0.5 + (r[2] * sr_ + u[2] * su_) * 0.5))
            g = MeshGeometry3D()
            g.Positions = pts
            g.TriangleIndices = Int32Collection(Array[Int32]([0, 1, 2, 0, 2, 3]))
            tc = PointCollection()
            for tx, ty in ((0, 1), (1, 1), (1, 0), (0, 0)):
                tc.Add(Point(tx, ty))
            g.TextureCoordinates = tc
            m_n = self._face_material(label, False)
            m_h = self._face_material(label, True)
            gm = GeometryModel3D(g, m_n)
            self.cube_faces.append((gm, m_n, m_h, view))
            grp.Children.Add(gm)
        vis = ModelVisual3D()
        vis.Content = grp
        self.cube_vp.Children.Add(vis)
        self.cube_cam = OrthographicCamera()
        self.cube_cam.Width = 1.85
        self.cube_cam.NearPlaneDistance = 0.1
        self.cube_cam.FarPlaneDistance = 50.0
        self.cube_vp.Camera = self.cube_cam
        

    def _cube_view_from_point(self, point):
        values = [point.X, point.Y, point.Z]
        normal = [(1.0 if value >= 0 else -1.0) if abs(value) >= 0.38 else 0.0 for value in values]
        xy = math.hypot(normal[0], normal[1])
        if not any(normal):
            return None
        az = math.degrees(math.atan2(normal[1], normal[0])) if xy else math.degrees(self.az)
        el = math.degrees(math.atan2(normal[2], xy))
        return az, max(-89.0, min(89.0, el))

    def _cube_snap_at(self, args):
        try:
            hit = VisualTreeHelper.HitTest(self.cube_vp, args.GetPosition(self.cube_vp))
            if isinstance(hit, RayMeshGeometry3DHitTestResult):
                return self._cube_view_from_point(hit.PointHit)
        except Exception:
            pass
        return None

    def _cube_face_at(self, args):
        try:
            res = VisualTreeHelper.HitTest(self.cube_vp, args.GetPosition(self.cube_vp))
            if isinstance(res, RayMeshGeometry3DHitTestResult):
                for f in self.cube_faces:
                    if res.ModelHit == f[0]:
                        return f
        except Exception:
            pass
        return None

    def _cube_hot(self, face):
        if face is self.cube_hot:
            return
        if self.cube_hot is not None:
            self.cube_hot[0].Material = self.cube_hot[1]
        self.cube_hot = face
        if face is not None:
            face[0].Material = face[2]

    @safe_view
    def cube_down(self, sender, args):
        if not self.row or args.ChangedButton != MouseButton.Left:
            return
        p = args.GetPosition(self.cube_host)
        self.cube_drag = [p.X, p.Y, p.X, p.Y, False]
        self.cube_host.CaptureMouse()
        args.Handled = True

    @safe_view
    def cube_move(self, sender, args):
        if self.cube_drag is None:
            self._cube_hot(self._cube_face_at(args))
            return
        p = args.GetPosition(self.cube_host)
        st = self.cube_drag
        if not st[4] and abs(p.X - st[0]) + abs(p.Y - st[1]) > 4:
            st[4] = True
            self._cube_hot(None)
        if st[4]:
            v = self
            v.az -= (p.X - st[2]) * 0.012
            v.el = max(-1.5, min(1.5, v.el + (p.Y - st[3]) * 0.012))
            v.apply()
        st[2],st[3]=p.X,p.Y
        args.Handled = True

    @safe_view
    def cube_up(self, sender, args):
        st = self.cube_drag
        if st is None:
            return
        self.cube_drag = None
        try:
            self.cube_host.ReleaseMouseCapture()
        except Exception:
            pass
        if not st[4]:
            view = self._cube_snap_at(args)
            if view is not None:
                self.az,self.el=map(math.radians,view)
                self.apply()
        args.Handled = True

    @safe_view
    def cube_leave(self, sender, args):
        if self.cube_drag is None:
            self._cube_hot(None)


    def remember(self,persist=True):
        if self.row is None or not hasattr(self,'target'):return
        host=self.w.viewHost
        if host.ActualHeight<1 or host.ActualWidth<1:return
        self.row['_camera']=(self.az,self.el,list(self.target),self.span,host.ActualWidth/host.ActualHeight)
        if persist and self.row.get('_key'):
            self.w.capture_record(self.row)

    def clear(self):
        self.drag=None
        self.remember()
        self.row=None
        self.stop_box()
        self.box_ui()
        self.v.Content=None
        self.w.overlay.Children.Clear()
        self.w.viewNote.Text='Select an element to inspect its position.'
        self.w.viewTitle.Text='3D COMPARISON'
        for cb in self.ctrl: cb.IsEnabled=False

    @safe_view
    def show(self,r):
        self.clear()
        a,b=r['old'],r['new']
        openings=[p for p in (a,b) if p]
        self.focus=[q for p in openings for q in (p['lo'],p['hi'])]
        self.origin=[(min(q[i] for q in self.focus)+max(q[i] for q in self.focus))/2. for i in range(3)]
        key=tuple(r['impact'])
        if key not in self.cache:
            if len(self.cache)>=16: self.cache.clear()
            self.cache[key]=self.api.assembly_shapes(self.w.doc,key)
        panels,skipped=self.cache[key]
        self.full=self.focus+[q for m in panels for q in m[0]]
        self.extent=max([100.]+[abs(p[i]-self.origin[i]) for p in self.full for i in range(3)])
        self.raw=[[],[],[]]
        notes=[]
        for j,(p,label,color) in enumerate(((a,'Previous',(255,76,92)),(b,'Current',colour(r['kind'])))):
            if not p:
                notes.append(label+' absent')
                continue
            shape=p.get('mesh')
            if not shape and j==0 and 'Flex' not in p.get('category','') and p.get('ends') and p.get('params',{}).get('pipe_diameter'):
                shape=pipe_mesh(p['ends'],p['params']['pipe_diameter']*.5)
            if not shape and j==1 and not self.offscreen:
                route=self.w.pipeRoutes.get((r.get('_linkId'),r['uid']))
                if route:shape=pipe_mesh(route[2],route[3])
            if not shape and j==1 and r.get('_linkId'):
                try:shape=self.api.current_surface(self.w.doc,r)
                except Exception:pass
            if not shape: notes.append(label+' shown as a bounds box')
            self.raw[j].append((shape or box(p),color,115 if j==0 else (255 if r['kind']=='Unchanged' else 182)))
        self.raw[2]=[(m,(255,142,0),115) for m in panels]
        if not key: notes.append('No affected panel')
        elif skipped: notes.append('Some current wall geometry unavailable')
        if panels and self.offscreen: notes.append('Orange shows current assembly walls')
        if a and b and a['lo']==b['lo'] and a['hi']==b['hi']:
            notes.append('Matching bounds')
        self.w.viewNote.Text=u'  ·  '.join(notes)
        self.w.viewTitle.Text=u'{}  /  {}  #{}'.format(r['kind'],(b or a)['family'],(b or a)['id'])
        for cb,items in zip(self.ctrl,self.raw):
            cb.IsEnabled=bool(items)
            cb.IsChecked=bool(items)
        if r['kind']=='Unchanged' and not self.offscreen:
            self.ctrl[0].IsChecked=False
        p=b or a
        dims=[p['hi'][i]-p['lo'][i] for i in range(3)]
        self.front=0. if dims[0]<dims[1] else -math.pi/2.
        if panels:
            pts=panels[0][0]
            # Face the broad vertical wall face, including rotated assemblies.
            best=0.
            for k in range(0,len(panels[0][1]),3):
                pa,pb,pc=[pts[i] for i in panels[0][1][k:k+3]]
                u=[pb[i]-pa[i] for i in range(3)]
                v=[pc[i]-pa[i] for i in range(3)]
                x,y=u[1]*v[2]-u[2]*v[1],u[2]*v[0]-u[0]*v[2]
                if x*x+y*y>best:
                    best=x*x+y*y
                    self.front=math.atan2(y,x)
        self.row=r
        if not self.offscreen:
            self.w.newLegend.Foreground=brush(colour(r['kind']),255)
            self.update_context()

        self.az,self.el=self.front+0.48,0.32
        self.limits=r.setdefault('_box',self.defaults())
        self.w.sectionOn.IsChecked=r.get('_clip',False)
        self.box_ui()
        camera=r.get('_camera')
        self.rebuild()
        if camera:
            self.az,self.el,target,self.span,aspect=camera
            self.target=list(target)
            self.apply()
        else:
            self.fit(False,bool(self.w.sectionOn.IsChecked))

    @safe_view
    def visible(self,*args):
        if not self.row:return
        group=Model3DGroup()
        group.Children.Add(AmbientLight(Color.FromRgb(165,165,175)))
        group.Children.Add(DirectionalLight(Color.FromRgb(95,95,95),Vector3D(-1,-2,-3)))
        pipe=(not self.offscreen and (self.row.get('_linkId'),self.row['uid']) in self.w.pipeRoutes)
        if pipe and self.ctrl[1].IsChecked:
            for m in self.items[1]:group.Children.Add(m)
        for m in self.background_models:group.Children.Add(m)
        for j in ((2,0) if pipe else (2,1,0)):
            if self.ctrl[j].IsChecked:
                for m in self.items[j]: group.Children.Add(m)
        group.Freeze()
        self.v.Content=group
        self.w.overlay.Children.Clear()
        self.lines=[]
        # The previous bounds are dashed, readable even behind the current surface.
        on=self.w.sectionOn.IsChecked
        if on:self.draw_box()
        old=self.row['old']
        if old and self.ctrl[0].IsChecked and self.items[0]:
            pts=box(old)[0]
            for n in range(8):
                for mask in (1,2,4):
                    if n & mask:continue
                    start,end=pts[n][:],pts[n|mask][:]
                    if on:
                        lo,hi=self.limits
                        if any(end[i]<lo[i] or start[i]>hi[i] for i in range(3)):continue
                        start=[max(start[i],lo[i]) for i in range(3)]
                        end=[min(end[i],hi[i]) for i in range(3)]
                    edge=Line()
                    edge.Stroke=brush((255,112,122),225)
                    edge.StrokeThickness=1.6
                    edge.StrokeDashArray=DoubleCollection()
                    edge.StrokeDashArray.Add(4.)
                    edge.StrokeDashArray.Add(3.)
                    self.w.overlay.Children.Add(edge)
                    self.lines.append((edge,start,end))
        if hasattr(self,'target'):self.apply()

    def fit(self,all_panels,box_fit=False,context=False):
        pts=self.limits if box_fit else (self.full if all_panels else self.focus)
        if context and self.world:pts=pts+self.world
        self.target=[]
        spans=[]
        for i in range(3):
            lo,hi=min(p[i] for p in pts),max(p[i] for p in pts)
            self.target.append((lo+hi)/2.-self.origin[i])
            spans.append(hi-lo)
        self.span=max(20.,math.sqrt(sum(x*x for x in spans))*(1.08 if all_panels else 1.42))
        self.apply()

    @safe_view
    def preset(self,s,e):
        if not self.row:return
        if s==self.w.isoView:self.az,self.el=self.front+0.48,0.32
        elif s==self.w.frontView:self.az,self.el=self.front,0.
        elif s==self.w.topView:self.az,self.el=-math.pi/2.,math.pi/2.
        else:
            self.fit(s==self.w.fitWall)
            return
        self.apply()

    def apply(self):
        w,h=self.w.viewHost.ActualWidth,self.w.viewHost.ActualHeight
        if min(w,h)<1:return
        ca,sa=math.cos(self.az),math.sin(self.az)
        ce,se=math.cos(self.el),math.sin(self.el)
        d=[ce*ca,ce*sa,se]
        self.right=[-sa,ca,0.]
        self.updir=[-se*ca,-se*sa,ce]
        for control in self.compass:
            ang=math.radians(float(control.Tag))-self.az
            control.RenderTransform.X=74.+72.*math.sin(ang)
            control.RenderTransform.Y=14.+15.5*math.cos(ang)
        self.cube_cam.Position=Point3D(*[3.6*x for x in d])
        self.cube_cam.LookDirection=Vector3D(*[-x for x in d])
        self.cube_cam.UpDirection=Vector3D(*self.updir)
        # Same 45-degree horizontal field of view and target orbit as Clash
        # Detective. Retain the stored span at the target plane, in mm.
        self.scale=min(w,h)/self.span
        dist=w/(2.*self.scale*math.tan(math.pi/8.))
        self.dist=dist
        near=max(dist*.01,.01)
        self.cam.Position=Point3D(*[self.target[i]+d[i]*dist for i in range(3)])
        self.cam.LookDirection=Vector3D(*[-x*dist for x in d])
        self.cam.UpDirection=Vector3D(0.,0.,1.) if abs(ce)>1.e-6 else Vector3D(*self.updir)
        self.cam.NearPlaneDistance=near
        self.cam.FarPlaneDistance=40.*dist+6.*self.extent+sum(abs(x) for x in self.target)+30480.
        handles=not self.offscreen and self.w.sectionOn.IsChecked and self.w.gripsOn.IsChecked
        if not self.lines and not handles:return
        focal=self.scale*dist
        def project(p):
            a=p[0]-self.origin[0]-self.target[0]
            b=p[1]-self.origin[1]-self.target[1]
            c=p[2]-self.origin[2]-self.target[2]
            radial=a*ca+b*sa
            return (-a*sa+b*ca,se*radial-ce*c,dist-ce*radial-se*c)
        def screen(q):
            k=focal/max(near,q[2])
            return (w*.5+k*q[0],h*.5+k*q[1])
        if handles:self.place_handles(project,screen,d)
        if not self.lines:return
        cache={}
        for edge,p,q in self.lines:
            if id(p) not in cache:cache[id(p)]=project(p)
            if id(q) not in cache:cache[id(q)]=project(q)
            a,b=cache[id(p)],cache[id(q)]
            if min(a[2],b[2])<near:
                if max(a[2],b[2])<near:
                    edge.Visibility=Visibility.Collapsed
                    continue
                if a[2]>b[2]:a,b=b,a
                t=(near-a[2])/(b[2]-a[2])
                a=(a[0]+t*(b[0]-a[0]),a[1]+t*(b[1]-a[1]),near)
            edge.Visibility=Visibility.Visible
            edge.X1,edge.Y1=screen(a)
            edge.X2,edge.Y2=screen(b)

    @safe_view
    def resize(self,*args):
        if self.row:self.apply()

    @safe_view
    def down(self,s,e):
        if self.boxdrag or self.cube_drag:return
        if self.row and s.CaptureMouse():
            p=e.GetPosition(s)
            shift=(Keyboard.Modifiers & ModifierKeys.Shift)==ModifierKeys.Shift
            mode='orbit' if e.ChangedButton==MouseButton.Left and not shift else 'pan'
            self.drag=(mode,p.X,p.Y)
            e.Handled=True

    @safe_view
    def lost(self,s,e):
        self.drag=None
        if self.boxdrag:self.finish_box()

    @safe_view
    def up(self,s,e):
        if self.boxdrag:self.finish_box()
        self.drag=None
        s.ReleaseMouseCapture()

    @safe_view
    def move(self,s,e):
        if self.boxdrag:
            if e.LeftButton==MouseButtonState.Pressed:self.move_box(e.GetPosition(s))
            else:
                self.finish_box()
                s.ReleaseMouseCapture()
            return
        if not self.drag or not self.row:return
        mode,lx,ly=self.drag
        p=e.GetPosition(s)
        dx,dy=p.X-lx,p.Y-ly
        if not dx and not dy:return
        self.drag=(mode,p.X,p.Y)
        if mode=='orbit':
            self.az-=dx*.008
            self.el=max(-1.5,min(1.5,self.el+dy*.008))
        else:
            for i in range(3):
                self.target[i]+=(-dx*self.right[i]+dy*self.updir[i])/self.scale
        self.apply()

    @safe_view
    def wheel(self,s,e):
        if not self.row or self.boxdrag:return
        self.span=max(1.,min(1.e8,self.span*math.pow(.88,e.Delta/120.)))
        self.apply()
        e.Handled=True


# Use the same mesh clipping, lights, bounds overlay and perspective projection as
# the live viewer. The detached render surface never changes the current selection.
from System.Windows.Controls import Grid, Viewport3D, CheckBox
from System.Windows.Media.Imaging import RenderTargetBitmap, BitmapFrame, PngBitmapEncoder
from System.Windows.Media import PixelFormats
from System import Convert
from System.IO import MemoryStream

class RenderSurface(object):
    def __init__(self):
        self.viewHost=Grid()
        self.viewHost.Background=brush((10,15,24),255)
        self.viewHost.ClipToBounds=True
        self.viewport=Viewport3D()
        self.overlay=Canvas()
        self.viewHost.Children.Add(self.viewport)
        self.viewHost.Children.Add(self.overlay)
        self.sectionOn=CheckBox()
        self.viewTitle=TextBlock()
        self.viewNote=TextBlock()

class Snapshots(Comparison):
    offscreen=True
    def __init__(self,live):
        self.api=live.api
        self.cache={}
        self.w=RenderSurface()
        self.w.doc=live.w.doc
        self.cam=PerspectiveCamera()
        self.cam.FieldOfView=45.0
        self.cam.NearPlaneDistance=0.1
        self.w.viewport.Camera=self.cam
        self.v=ModelVisual3D()
        self.w.viewport.Children.Add(self.v)
        self.compass=[]
        self.cube_cam=OrthographicCamera()
        self.ctrl=[CheckBox() for i in range(3)]
        self.row=None

    def clear(self):
        self.row=None
        self.w.overlay.Children.Clear()
        self.v.Content=None

    def box_ui(self):
        pass

    def prepare(self,row):
        camera=row.get('_camera')
        ratio=camera[4] if camera else 1.4
        self.width=int(max(1,round(900.*min(1.,ratio))))
        self.height=int(max(1,round(900./max(1.,ratio))))
        host=self.w.viewHost
        host.Width,host.Height=self.width,self.height
        host.Measure(Size(self.width,self.height))
        host.Arrange(Rect(0,0,self.width,self.height))
        host.UpdateLayout()
        self.show(dict(row))
        return self.w.viewNote.Text

    def png(self,index):
        # Use current panel geometry as shared context in all three views.
        for i,cb in enumerate(self.ctrl):
            cb.IsChecked=(i==2 or index==2 or index==i) and not (i==0 and index==2 and self.row['kind']=='Unchanged')
        self.visible()
        self.w.viewHost.UpdateLayout()
        bitmap=RenderTargetBitmap(self.width,self.height,96.,96.,PixelFormats.Pbgra32)
        bitmap.Render(self.w.viewHost)
        encoder=PngBitmapEncoder()
        encoder.Frames.Add(BitmapFrame.Create(bitmap))
        stream=MemoryStream()
        try:
            encoder.Save(stream)
            return Convert.ToBase64String(stream.ToArray())
        finally:
            stream.Dispose()
