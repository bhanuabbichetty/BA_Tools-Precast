import math
import clr
clr.AddReference('WindowsBase')
clr.AddReference('PresentationFramework')
clr.AddReference('PresentationCore')
from System import Array, Convert
from System.IO import MemoryStream
from System.Windows import Size, Rect
from System.Windows.Controls import Border, Viewport3D
from System.Windows.Media import Color, SolidColorBrush, Int32Collection, PixelFormats
from System.Windows.Media.Media3D import (Point3D, Vector3D, Point3DCollection,
    MeshGeometry3D, GeometryModel3D, DiffuseMaterial, Model3DGroup,
    ModelVisual3D, AmbientLight, DirectionalLight, OrthographicCamera)
from System.Windows.Media.Imaging import RenderTargetBitmap, PngBitmapEncoder, BitmapFrame


def render_pair(raw, viewpoint=None, width=800, height=500):
    va,ia,vb,ib = raw
    if not va or not ia or not vb or not ib:
        raise ValueError('Geometry is unavailable for one or both clash elements.')
    vertices = [va,vb]
    low = [min(min(v[i::3]) for v in vertices) for i in range(3)]
    high = [max(max(v[i::3]) for v in vertices) for i in range(3)]
    origin = [(low[i]+high[i])/2 for i in range(3)]
    root = Model3DGroup()
    root.Children.Add(AmbientLight(Color.FromRgb(150,150,150)))
    root.Children.Add(DirectionalLight(Color.FromRgb(180,180,180),Vector3D(-1,-2,-3)))
    root.Children.Add(DirectionalLight(Color.FromRgb(80,80,80),Vector3D(1,1,2)))
    for vx,ix,rgb,alpha in ((va,ia,(255,140,0),210),(vb,ib,(61,156,255),255)):
        mesh = MeshGeometry3D()
        points = Point3DCollection()
        for k in range(0,len(vx),3):
            points.Add(Point3D(vx[k]-origin[0],vx[k+1]-origin[1],vx[k+2]-origin[2]))
        mesh.Positions = points
        mesh.TriangleIndices = Int32Collection(Array[int](ix))
        material = DiffuseMaterial(SolidColorBrush(Color.FromArgb(alpha,*rgb)))
        model = GeometryModel3D(mesh,material)
        model.BackMaterial = material
        root.Children.Add(model)
    visual = ModelVisual3D()
    visual.Content = root
    viewport = Viewport3D()
    viewport.Children.Add(visual)
    az,el = math.radians(-50),math.radians(30)
    if viewpoint:
        az = float(viewpoint['az'])
        el = max(math.radians(-85),min(math.radians(85),float(viewpoint['el'])))
    direction = [math.cos(el)*math.cos(az),math.cos(el)*math.sin(az),math.sin(el)]
    right = [-math.sin(az),math.cos(az),0.0]
    up = [-math.sin(el)*math.cos(az),-math.sin(el)*math.sin(az),math.cos(el)]
    corners = [[(high[i] if bit & (1<<i) else low[i])-origin[i] for i in range(3)] for bit in range(8)]
    projected_w = max(sum(p[i]*right[i] for i in range(3)) for p in corners)-min(sum(p[i]*right[i] for i in range(3)) for p in corners)
    projected_h = max(sum(p[i]*up[i] for i in range(3)) for p in corners)-min(sum(p[i]*up[i] for i in range(3)) for p in corners)
    camera = OrthographicCamera()
    camera.Width = max(projected_w,projected_h*width/float(height),0.1)*1.18
    radius = max(math.sqrt(sum((high[i]-low[i])**2 for i in range(3))),1.0)
    camera.Position = Point3D(*[d*radius*3 for d in direction])
    camera.LookDirection = Vector3D(*[-d for d in direction])
    camera.UpDirection = Vector3D(*up)
    camera.NearPlaneDistance = radius*0.01
    camera.FarPlaneDistance = radius*10
    viewport.Camera = camera
    host = Border()
    host.Background = SolidColorBrush(Color.FromRgb(240,244,249))
    host.Child = viewport
    host.Width,host.Height = width,height
    host.Measure(Size(width,height))
    host.Arrange(Rect(0,0,width,height))
    host.UpdateLayout()
    image = RenderTargetBitmap(width,height,96.,96.,PixelFormats.Pbgra32)
    image.Render(host)
    encoder = PngBitmapEncoder()
    encoder.Frames.Add(BitmapFrame.Create(image))
    stream = MemoryStream()
    try:
        encoder.Save(stream)
        return Convert.ToBase64String(stream.ToArray())
    finally:
        stream.Dispose()
        host.Child = None
