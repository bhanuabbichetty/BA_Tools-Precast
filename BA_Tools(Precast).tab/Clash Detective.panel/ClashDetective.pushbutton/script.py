# -*- coding: utf-8 -*-
"""Clash Detective for Revit.

Pick two sets of categories, run a geometry-based hard-clash test, and review
every clash in a 3D viewer embedded in the window (ghosted model, coloured
clash pair, red overlap box, orbit / pan / zoom). Works with RVT links.

Safety design (why this does not take Revit down):
  * __persistentengine__ = True  -> the modeless window and its callbacks keep a
    live script engine after the command returns (without it, the first click
    calls into a dead engine and Revit dies with "unrecoverable error").
  * Every WPF event handler is wrapped so a Python error can never escape into
    the Revit dispatcher.
  * The Revit API is only touched from an ExternalEvent, in short time slices,
    so the UI stays responsive and the run can be cancelled.
  * Geometry is read from link *documents* (never from the link instance),
    over-complex solids are skipped, solids are bounding-box culled before any
    Boolean, and native geometry objects are disposed.
  * The 3D viewer works on plain numbers only (no Revit objects).
"""
__title__ = 'Clash\nDetective'
__author__ = 'Bhanu Prakash A'
__doc__ = ('Geometry-based clash detection between two sets of categories, '
           'with an embedded 3D viewer, results browser and CSV/HTML export.')
__persistentengine__ = True

import os
import re
import sys
import json
import math
import time
import review_utils
reload(review_utils)
import uuid
import imp
coord = imp.load_source('ba_coordination_paths', os.path.join(
    os.path.dirname(os.path.dirname(__file__)), 'ba_coordination_paths.py'))

import clr
clr.AddReference('PresentationFramework')
clr.AddReference('PresentationCore')
clr.AddReference('WindowsBase')
clr.AddReference('System')
clr.AddReference('System.Windows.Forms')
import html_snapshot
reload(html_snapshot)
from System import Enum, Array, IntPtr, Int32
from System.Runtime.InteropServices import Marshal
from System.Windows.Forms import Screen as WinScreen
from System.Collections.Generic import List
from System.IO import File
from System.Text import UTF8Encoding
from System.Net import WebUtility
from System.Windows import (FontWeights, VerticalAlignment, Visibility, Window, WindowStyle, ResizeMode,
                            SizeToContent, Thickness, SystemParameters,
                            WindowStartupLocation, WindowState)
from System.Windows.Interop import WindowInteropHelper, HwndSource, HwndSourceHook
from System.Diagnostics import Process
from System.Windows.Controls import CheckBox, Button, StackPanel, Orientation, ComboBoxItem, Canvas
from System.Windows.Input import MouseButton, MouseButtonState, Keyboard, ModifierKeys
from System.Windows.Media import (SolidColorBrush, Int32Collection, VisualBrush,
                                  VisualTreeHelper, PointCollection, LinearGradientBrush)
from System.Windows.Controls import TextBlock, Border
from System.Windows import Size, Rect, HorizontalAlignment, Point
from System.Windows.Media import Color as WColor
from System.Windows.Media.Media3D import (
    Point3D, Vector3D, Point3DCollection, MeshGeometry3D, GeometryModel3D,
    DiffuseMaterial, EmissiveMaterial, MaterialGroup, Model3DGroup,
    ModelVisual3D, PerspectiveCamera, OrthographicCamera, AmbientLight, DirectionalLight,
    RayMeshGeometry3DHitTestResult)

from Autodesk.Revit.DB import (
    BoundingBoxXYZ, BuiltInCategory, BuiltInParameter, BooleanOperationsType,
    BooleanOperationsUtils, CategoryType, Color, DisplayStyle, Element,
    ElementId, ElementMulticategoryFilter, FamilyInstance, FilteredElementCollector,
    FillPatternElement, GeometryInstance, JoinGeometryUtils, Options,
    OverrideGraphicSettings, Solid, TemporaryViewMode, Transaction, View3D,
    ViewDetailLevel, ViewFamily, ViewFamilyType, XYZ,
    RevitLinkInstance, SolidUtils, Outline, BoundingBoxIntersectsFilter,
    AssemblyInstance)
from Autodesk.Revit.UI import IExternalEventHandler, ExternalEvent

from pyrevit import forms, revit, script

logger = script.get_logger()
doc = revit.doc
uidoc = revit.uidoc

TIMES = u'\u00d7'
VIEW_NAME = 'Clash Detective 3D'
MM_TO_FT = 1.0 / 304.8
CM3_TO_FT3 = 1.0 / 28316.8466
FT3_TO_CM3 = 28316.8466
COLOR_A = Color(255, 140, 0)
COLOR_B = Color(61, 156, 255)
LINK_CAT = int(BuiltInCategory.OST_RvtLinks)

MAX_FACES = 3000          # solids with more faces are skipped (kernel-crash guard)
MAX_PAIRS = 120000        # hard stop for the number of solid pairs tested
MAX_LINK_ENTRIES = 60000  # max linked elements pulled in per set
CONTEXT_MAX_TRI = 150000  # triangle budget for the ghost model
PAIR_MAX_TRI = 80000      # triangle budget per clash element
CACHE_LIMIT = 300         # solid lists kept in memory during a run
SLICE_S = 0.15            # seconds of Revit-API work per external-event slice
STATS = {}

ARCH_CATS = ['OST_Walls', 'OST_Floors', 'OST_Ceilings', 'OST_Doors', 'OST_Windows',
             'OST_Stairs', 'OST_Roofs', 'OST_Ramps', 'OST_CurtainWallPanels', 'OST_CurtainWallMullions']
STRUCT_CATS = ['OST_StructuralColumns', 'OST_Columns', 'OST_StructuralFraming',
               'OST_StructuralFoundation', 'OST_Floors', 'OST_Walls', 'OST_StructConnections']
DUCT_CATS = ['OST_DuctCurves', 'OST_FlexDuctCurves', 'OST_DuctFitting', 'OST_DuctAccessory']
PIPE_TRAY_CATS = ['OST_PipeCurves', 'OST_FlexPipeCurves', 'OST_PipeFitting', 'OST_PipeAccessory',
                  'OST_CableTray', 'OST_CableTrayFitting', 'OST_Conduit', 'OST_ConduitFitting']
MEP_CATS = DUCT_CATS + PIPE_TRAY_CATS + ['OST_MechanicalEquipment', 'OST_DuctTerminal',
            'OST_PlumbingFixtures', 'OST_Sprinklers', 'OST_ElectricalEquipment',
            'OST_ElectricalFixtures', 'OST_LightingFixtures', 'OST_LightingDevices',
            'OST_CommunicationDevices', 'OST_DataDevices', 'OST_FireAlarmDevices',
            'OST_SecurityDevices', 'OST_TelephoneDevices']
# Stable built-in category names work with translated Revit installations too.
PRESETS = [
    (u'Ceilings %s Columns' % TIMES, ['OST_Ceilings'], ['OST_StructuralColumns', 'OST_Columns']),
    (u'Architecture %s Structure' % TIMES, ARCH_CATS, STRUCT_CATS),
    (u'Structure %s MEP' % TIMES, STRUCT_CATS, MEP_CATS),
    (u'Ducts %s Pipes / Trays' % TIMES, DUCT_CATS, PIPE_TRAY_CATS),
]
PRESET_ROLES = [('Architecture', 'Structure'), ('Architecture', 'Structure'),
                ('Structure', 'MEP'), ('MEP', 'MEP')]


def category_ints(names):
    return set(int(getattr(BuiltInCategory, n)) for n in names
               if getattr(BuiltInCategory, n, None) is not None)


def model_discipline(name):
    """Use explicit filename tokens, never substrings such as AM."""
    tokens = set(re.findall(r'[A-Z0-9]+', (name or '').upper()))
    if tokens.intersection(['ST', 'STR', 'STRUCT', 'STRUCTURE', 'STRUCTURAL']):
        return 'Structure'
    if tokens.intersection(['AR', 'ARC', 'ARCH', 'ARCHITECTURE', 'ARCHITECTURAL',
                            'ID', 'INTERIOR', 'FAC', 'FACADE']):
        return 'Architecture'
    if tokens.intersection(['MEP', 'ME', 'MC', 'HVAC', 'EL', 'ELEC', 'ELECTRICAL',
                            'PL', 'PLB', 'PLUMBING', 'DR', 'WF', 'FF', 'FP',
                            'MECHANICAL', 'FIRE', 'DRAINAGE']):
        return 'MEP'
    return None


# categories that never carry usable 3D geometry
_SKIP_NAMES = ['OST_Materials', 'OST_ProjectInformation', 'OST_HVAC_Zones', 'OST_Sheets',
               'OST_Viewports', 'OST_Views', 'OST_Schedules', 'OST_Rooms', 'OST_Areas',
               'OST_MEPSpaces', 'OST_Lines', 'OST_Grids', 'OST_Levels', 'OST_Cameras',
               'OST_ScheduleGraphics', 'OST_Revisions', 'OST_RevisionClouds']
SKIP_CATS = set()
for _n in _SKIP_NAMES:
    _b = getattr(BuiltInCategory, _n, None)
    if _b is not None:
        SKIP_CATS.add(int(_b))


# --------------------------------------------------------------------------
# pure geometry helpers (no Revit / WPF objects)  <PURE>
# --------------------------------------------------------------------------
def add_box(vx, ix, lo, hi):
    """Append an axis-aligned box (8 verts, 12 tris) to flat lists."""
    base = len(vx) // 3
    for xb in (lo[0], hi[0]):
        for yb in (lo[1], hi[1]):
            for zb in (lo[2], hi[2]):
                vx.extend([xb, yb, zb])
    for a, b, c, d in ((0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1),
                       (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)):
        ix.extend([base + a, base + b, base + c, base + a, base + c, base + d])


def add_edges(vx, ix, lo, hi, t):
    """Append the 12 edges of a box as thin beams of half-thickness t."""
    for ax in range(3):
        o1, o2 = [i for i in range(3) if i != ax]
        for v1 in (lo[o1], hi[o1]):
            for v2 in (lo[o2], hi[o2]):
                a = [0.0, 0.0, 0.0]
                b = [0.0, 0.0, 0.0]
                a[ax], b[ax] = lo[ax] - t, hi[ax] + t
                a[o1], b[o1] = v1 - t, v1 + t
                a[o2], b[o2] = v2 - t, v2 + t
                add_box(vx, ix, a, b)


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


def clip_mesh(vx, ix, lo, hi):
    """Crop a triangle mesh (flat lists) to the axis-aligned box lo..hi."""
    ox, oi = [], []
    remap = {}
    for k in range(0, len(ix), 3):
        ids = (ix[k], ix[k + 1], ix[k + 2])
        pts = [(vx[i * 3], vx[i * 3 + 1], vx[i * 3 + 2]) for i in ids]
        outside = False
        inside = True
        for ax in range(3):
            c0, c1, c2 = pts[0][ax], pts[1][ax], pts[2][ax]
            mnv = min(c0, c1, c2)
            mxv = max(c0, c1, c2)
            if mxv < lo[ax] or mnv > hi[ax]:
                outside = True
                break
            if mnv < lo[ax] or mxv > hi[ax]:
                inside = False
        if outside:
            continue
        if inside:
            for i, p in zip(ids, pts):
                n = remap.get(i)
                if n is None:
                    n = len(ox) // 3
                    remap[i] = n
                    ox.extend(p)
                oi.append(n)
            continue
        poly = pts
        for ax in range(3):
            poly = _clip_poly(poly, ax, lo[ax], True)
            if len(poly) < 3:
                break
            poly = _clip_poly(poly, ax, hi[ax], False)
            if len(poly) < 3:
                break
        if len(poly) < 3:
            continue
        base = len(ox) // 3
        for p in poly:
            ox.extend(p)
        for j in range(1, len(poly) - 1):
            oi.extend([base, base + j, base + j + 1])
    return ox, oi


def vbounds(vx):
    """(lo, hi) of a flat xyz list, or None."""
    if not vx:
        return None
    xs, ys, zs = vx[0::3], vx[1::3], vx[2::3]
    return ((min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs)))


def union_bounds(a, b):
    if a is None:
        return b
    if b is None:
        return a
    return (tuple(min(a[0][i], b[0][i]) for i in range(3)),
            tuple(max(a[1][i], b[1][i]) for i in range(3)))


def crop_bounds(c, margin):
    offsets = c.Crop or [margin] * 6
    return ([c.mn[i] - offsets[2*i] for i in range(3)],
            [c.mx[i] + offsets[2*i+1] for i in range(3)])


def camera_vectors(az, el):
    """Unit vector target->camera, right vector, up vector for yaw/pitch."""
    ce = math.cos(el)
    d = (ce * math.cos(az), ce * math.sin(az), math.sin(el))
    look = (-d[0], -d[1], -d[2])
    rx, ry = look[1], -look[0]
    n = math.sqrt(rx * rx + ry * ry) or 1.0
    right = (rx / n, ry / n, 0.0)
    up = (right[1] * look[2] - right[2] * look[1],
          right[2] * look[0] - right[0] * look[2],
          right[0] * look[1] - right[1] * look[0])
    return d, right, up
# </PURE>


# --------------------------------------------------------------------------
# Revit helpers
# --------------------------------------------------------------------------
def eid_int(eid):
    """ElementId -> int, works before and after Revit 2024."""
    try:
        return int(eid.Value)
    except AttributeError:
        return int(eid.IntegerValue)


def doc_ok():
    try:
        return doc is not None and doc.IsValidObject
    except Exception:
        return False


def ename(e):
    try:
        from pyrevit.revit.db.query import get_name
        return get_name(e) or ''
    except Exception:
        return ''


def label_of(e):
    try:
        t = e.Document.GetElement(e.GetTypeId())
        if t is not None:
            fam = getattr(t, 'FamilyName', '') or ''
            tn = ename(t)
            return u'{0}: {1}'.format(fam, tn) if fam else tn
    except Exception:
        pass
    return ename(e)


def cat_of(e):
    try:
        return e.Category.Name
    except Exception:
        return u'?'


def level_of(e):
    try:
        lid = e.LevelId
        if lid is not None and lid != ElementId.InvalidElementId:
            lv = e.Document.GetElement(lid)
            if lv is not None:
                return ename(lv)
    except Exception:
        pass
    for bip in (BuiltInParameter.FAMILY_LEVEL_PARAM,
                BuiltInParameter.SCHEDULE_LEVEL_PARAM,
                BuiltInParameter.WALL_BASE_CONSTRAINT):
        try:
            p = e.get_Parameter(bip)
            if p is not None and p.HasValue:
                lv = e.Document.GetElement(p.AsElementId())
                if lv is not None:
                    return ename(lv)
        except Exception:
            pass
    if isinstance(e, AssemblyInstance):
        try:
            for mid in e.GetMemberIds():
                member = e.Document.GetElement(mid)
                if member is not None and not isinstance(member, AssemblyInstance):
                    level = level_of(member)
                    if level:
                        return level
        except Exception:
            pass
    return u''


def make_state_path():
    base = os.path.join(os.environ.get('APPDATA', os.path.expanduser('~')), 'ClashDetective')
    try:
        if not os.path.isdir(base):
            os.makedirs(base)
    except Exception:
        pass
    title = re.sub(r'[^\w\-. ]+', '_', doc.Title)
    return os.path.join(base, title + '.json')


def solid_fill_id():
    for fp in FilteredElementCollector(doc).OfClass(FillPatternElement):
        try:
            if fp.GetFillPattern().IsSolidFill:
                return fp.Id
        except Exception:
            pass
    return ElementId.InvalidElementId


def make_override(color, solid_id):
    o = OverrideGraphicSettings()
    o.SetProjectionLineColor(color)
    try:
        if solid_id != ElementId.InvalidElementId:
            o.SetSurfaceForegroundPatternId(solid_id)
            o.SetSurfaceForegroundPatternColor(color)
    except Exception:
        pass
    return o


def csv_cell(v):
    s = u'{0}'.format(v)
    if u',' in s or u'"' in s or u'\n' in s:
        s = u'"' + s.replace(u'"', u'""') + u'"'
    return s


def write_text(path, text):
    coord.write_new(path, text)


def safe(fn):
    """Decorator for WPF handlers: an exception must never reach the Revit dispatcher."""
    def wrapper(self, *args):
        try:
            return fn(self, *args)
        except Exception as ex:
            try:
                logger.error('Clash Detective: {0}'.format(ex))
                self.txt_summary.Text = u'Error: {0}'.format(ex)
            except Exception:
                pass
    return wrapper


# --------------------------------------------------------------------------
# geometry extraction
# --------------------------------------------------------------------------
def _opts(level):
    o = Options()
    o.ComputeReferences = False
    o.IncludeNonVisibleObjects = False
    o.DetailLevel = level
    return o


_OPTS_MED = _opts(ViewDetailLevel.Medium)
_OPTS_FINE = _opts(ViewDetailLevel.Fine)


def _collect_solids(geom, out):
    for g in geom:
        if isinstance(g, Solid):
            try:
                if g.Volume > 1e-9 and g.Faces.Size > 0:
                    if g.Faces.Size > MAX_FACES:
                        STATS['complex'] = STATS.get('complex', 0) + 1
                    else:
                        out.append(g)
            except Exception:
                pass
        elif isinstance(g, GeometryInstance):
            try:
                _collect_solids(g.GetInstanceGeometry(), out)
            except Exception:
                pass


def _box_of(sol):
    """World-space (lo, hi) of a solid, or None."""
    try:
        bb = sol.GetBoundingBox()
        tr = bb.Transform
        p1 = tr.OfPoint(bb.Min)
        p2 = tr.OfPoint(bb.Max)
        return ((min(p1.X, p2.X), min(p1.Y, p2.Y), min(p1.Z, p2.Z)),
                (max(p1.X, p2.X), max(p1.Y, p2.Y), max(p1.Z, p2.Z)))
    except Exception:
        return None


def get_solids(ent, opts):
    """List of (solid, lo, hi, owned) in HOST coordinates. owned=True solids are
    our own transformed copies and must be released with release()."""
    raw = []
    try:
        if ent.mem:
            for mid in ent.mem:
                try:
                    m = doc.GetElement(mid)
                    g = m.get_Geometry(opts) if m is not None else None
                    if g is not None:
                        _collect_solids(g, raw)
                except Exception:
                    continue
        else:
            geom = ent.el.get_Geometry(opts)
            if geom is not None:
                _collect_solids(geom, raw)
    except Exception:
        pass
    out = []
    for sol in raw:
        owned = False
        if ent.xf is not None:
            try:
                sol = SolidUtils.CreateTransformed(sol, ent.xf)
                owned = True
            except Exception:
                continue
        bx = _box_of(sol)
        if bx is None:
            continue
        out.append((sol, bx[0], bx[1], owned))
    return out


def release(sols):
    for s, lo, hi, owned in sols:
        if owned:
            try:
                s.Dispose()
            except Exception:
                pass


def _bb_hit(lo1, hi1, lo2, hi2):
    for i in range(3):
        if hi1[i] < lo2[i] or hi2[i] < lo1[i]:
            return False
    return True


def intersect_solids(sa, sb):
    """Returns (volume_ft3, mins, maxs, failed_count)."""
    vol = 0.0
    mn = None
    mx = None
    failed = 0
    for a, alo, ahi, _o1 in sa:
        for b, blo, bhi, _o2 in sb:
            if not _bb_hit(alo, ahi, blo, bhi):
                continue            # not touching: skip the expensive boolean
            try:
                r = BooleanOperationsUtils.ExecuteBooleanOperation(
                    a, b, BooleanOperationsType.Intersect)
            except Exception:
                failed += 1
                continue
            if r is None:
                continue
            try:
                v = r.Volume
            except Exception:
                v = 0.0
            bx = _box_of(r) if v > 1e-9 else None
            try:
                r.Dispose()
            except Exception:
                pass
            if v <= 1e-9 or bx is None:
                continue
            vol += v
            lo, hi = bx
            if mn is None:
                mn, mx = lo, hi
            else:
                mn = (min(mn[0], lo[0]), min(mn[1], lo[1]), min(mn[2], lo[2]))
                mx = (max(mx[0], hi[0]), max(mx[1], hi[1]), max(mx[2], hi[2]))
    return vol, mn, mx, failed


def tri_solid(sol, lod, vx, ix, cap):
    """Triangulate a solid into flat lists (vx: xyz floats, ix: vertex indices)."""
    for face in sol.Faces:
        if cap and len(ix) // 3 >= cap:
            return
        m = None
        try:
            m = face.Triangulate(lod)
            if m is None:
                continue
            n = m.NumTriangles
            if n <= 0:
                continue
            base = len(vx) // 3
            for p in m.Vertices:
                vx.append(p.X)
                vx.append(p.Y)
                vx.append(p.Z)
            for k in range(n):
                t = m.get_Triangle(k)
                ix.append(base + int(t.get_Index(0)))
                ix.append(base + int(t.get_Index(1)))
                ix.append(base + int(t.get_Index(2)))
        except Exception:
            pass
        finally:
            if m is not None:
                try:
                    m.Dispose()
                except Exception:
                    pass


class Entry(object):
    """One element taking part in the test (host element or element inside a link)."""
    __slots__ = ('el', 'id', 'uid', 'mn', 'mx', 'link', 'xf', 'mem')

    def __init__(self, el, mn, mx, link=None, xf=None, mem=None):
        self.mem = mem              # member ids when el is an assembly
        self.el = el
        self.id = eid_int(el.Id)
        self.link = link            # RevitLinkInstance or None
        self.xf = xf                # link -> host transform or None
        self.uid = (eid_int(link.Id) if link is not None else 0, self.id)
        self.mn = mn
        self.mx = mx


_ZERO = (0.0, 0.0, 0.0)


def fetch_entry(ref):
    """Re-acquire an element from stored ids: ref = (link_instance_id | None, element_id)."""
    link_id, eid = ref
    try:
        if link_id is None:
            e = doc.GetElement(eid)
            if e is None:
                return None
            mem = None
            if isinstance(e, AssemblyInstance):
                mem = set(m for m in e.GetMemberIds())
            return Entry(e, _ZERO, _ZERO, None, None, mem)
        li = doc.GetElement(link_id)
        if li is None:
            return None
        ld = li.GetLinkDocument()
        if ld is None:
            return None
        e = ld.GetElement(eid)
        if e is None:
            return None
        return Entry(e, _ZERO, _ZERO, li, li.GetTotalTransform())
    except Exception:
        return None


def _bb_to_host(bb, xf):
    pts = []
    for x in (bb.Min.X, bb.Max.X):
        for y in (bb.Min.Y, bb.Max.Y):
            for z in (bb.Min.Z, bb.Max.Z):
                p = XYZ(x, y, z)
                pts.append(xf.OfPoint(p) if xf is not None else p)
    return ((min(p.X for p in pts), min(p.Y for p in pts), min(p.Z for p in pts)),
            (max(p.X for p in pts), max(p.Y for p in pts), max(p.Z for p in pts)))


class Grid(object):
    """Simple XY hash grid for broad-phase culling."""

    def __init__(self, cell=20.0):
        self.cell = cell
        self.cells = {}

    def _range(self, lo, hi):
        return range(int(math.floor(lo / self.cell)), int(math.floor(hi / self.cell)) + 1)

    def add(self, idx, ent):
        for x in self._range(ent.mn[0], ent.mx[0]):
            for y in self._range(ent.mn[1], ent.mx[1]):
                self.cells.setdefault((x, y), []).append(idx)

    def query(self, ent, pad):
        found = set()
        for x in self._range(ent.mn[0] - pad, ent.mx[0] + pad):
            for y in self._range(ent.mn[1] - pad, ent.mx[1] + pad):
                lst = self.cells.get((x, y))
                if lst:
                    found.update(lst)
        return found


def boxes_overlap(a, b, pad):
    for i in range(3):
        if a.mx[i] + pad < b.mn[i] or b.mx[i] + pad < a.mn[i]:
            return False
    return True


def union_box(ents):
    if not ents:
        return None
    mn = [min(e.mn[i] for e in ents) for i in range(3)]
    mx = [max(e.mx[i] for e in ents) for i in range(3)]
    return (tuple(mn), tuple(mx))


def collect_host_entries(cat_ids):
    ids = [c for c in cat_ids if eid_int(c) != LINK_CAT]
    out = []
    if not ids:
        return out
    flt = ElementMulticategoryFilter(List[ElementId](ids))
    for e in FilteredElementCollector(doc).WherePasses(flt).WhereElementIsNotElementType():
        if isinstance(e, AssemblyInstance):
            try:
                mem = set(m for m in e.GetMemberIds())
                los, his = [], []
                for mid in mem:
                    m = doc.GetElement(mid)
                    mb = m.get_BoundingBox(None) if m is not None else None
                    if mb is not None:
                        lo_, hi_ = _bb_to_host(mb, None)
                        los.append(lo_)
                        his.append(hi_)
                if los:
                    mn = tuple(min(p[i] for p in los) for i in range(3))
                    mx = tuple(max(p[i] for p in his) for i in range(3))
                    out.append(Entry(e, mn, mx, None, None, mem))
            except Exception:
                pass
            continue
        try:
            bb = e.get_BoundingBox(None)
        except Exception:
            bb = None
        if bb is not None:
            mn, mx = _bb_to_host(bb, None)
            out.append(Entry(e, mn, mx))
    return out


def link_family_name(e, ld, cache):
    """Family name of a linked element (cached per type id)."""
    try:
        tid = e.GetTypeId()
        k = eid_int(tid)
        v = cache.get(k)
        if v is None:
            sym = ld.GetElement(tid)
            v = u''
            if sym is not None:
                v = getattr(sym, 'FamilyName', None) or ename(sym) or u''
            cache[k] = v
        return v
    except Exception:
        return u''


def scan_links():
    """[(link file name, RevitLinkType id int)] of every loaded link type."""
    out = {}
    try:
        for li in FilteredElementCollector(doc).OfClass(RevitLinkInstance):
            try:
                if li.GetLinkDocument() is None:
                    continue
                tid = li.GetTypeId()
                k = eid_int(tid)
                if k not in out:
                    t = doc.GetElement(tid)
                    out[k] = ename(t) if t is not None else ename(li)
            except Exception:
                continue
    except Exception:
        pass
    rows = [(v, k) for k, v in out.items()]
    rows.sort(key=lambda t: t[0].lower())
    return rows


def scan_link_families():
    """[(link title, family name, category name, count)] for every loaded RVT link."""
    out = {}
    seen = set()
    try:
        links = list(FilteredElementCollector(doc).OfClass(RevitLinkInstance))
    except Exception:
        return []
    with forms.ProgressBar(title='Scanning linked families... ({value} of {max_value})',
                           cancellable=False) as pb:
        for i, li in enumerate(links):
            pb.update_progress(i, len(links))
            try:
                ld = li.GetLinkDocument()
            except Exception:
                ld = None
            if ld is None:
                continue
            title = ld.Title
            if title in seen:
                continue
            seen.add(title)
            cache = {}
            try:
                col = (FilteredElementCollector(ld).OfClass(FamilyInstance)
                       .WhereElementIsNotElementType())
                for e in col:
                    try:
                        if e.ViewSpecific:
                            continue
                        cat = e.Category
                        if cat is None or cat.CategoryType != CategoryType.Model:
                            continue
                        fam = link_family_name(e, ld, cache)
                        if not fam:
                            continue
                        k = (title, fam)
                        if k in out:
                            out[k][1] += 1
                        else:
                            out[k] = [cat.Name, 1]
                    except Exception:
                        continue
            except Exception:
                continue
    rows = [(k[0], k[1], v[0], v[1]) for k, v in out.items()]
    rows.sort(key=lambda r: (r[0].lower(), r[1].lower()))
    return rows


def collect_link_entries(near_box, pad, all_links=True, fams=None, only_ids=None, category_ids=None):
    """Model elements of every loaded Revit link that lie near `near_box`
    (host coordinates). Geometry comes from the LINK document, never from the
    link instance itself (that is one giant solid soup that crashes Revit)."""
    out = []
    if category_ids is not None and not category_ids:
        return out
    for li in FilteredElementCollector(doc).OfClass(RevitLinkInstance):
        if only_ids is not None and eid_int(li.GetTypeId()) not in only_ids:
            continue
        try:
            ld = li.GetLinkDocument()
        except Exception:
            ld = None
        if ld is None:
            STATS['unloaded'] = STATS.get('unloaded', 0) + 1
            continue
        xf = li.GetTotalTransform()
        wanted = None
        if fams or not all_links:
            wanted = set(f for (t, f) in (fams or ()) if t == ld.Title)
            if not wanted:
                continue
        fcache = {}
        try:
            col = FilteredElementCollector(ld).WhereElementIsNotElementType()
            if category_ids is not None:
                col = col.WherePasses(ElementMulticategoryFilter(List[ElementId](
                    [ElementId(i) for i in category_ids])))
            if wanted is not None:
                col = col.OfClass(FamilyInstance)
            if near_box is not None:
                lo, hi = near_box
                inv = xf.Inverse
                corners = [inv.OfPoint(XYZ(x, y, z))
                           for x in (lo[0] - pad, hi[0] + pad)
                           for y in (lo[1] - pad, hi[1] + pad)
                           for z in (lo[2] - pad, hi[2] + pad)]
                omin = XYZ(min(p.X for p in corners), min(p.Y for p in corners), min(p.Z for p in corners))
                omax = XYZ(max(p.X for p in corners), max(p.Y for p in corners), max(p.Z for p in corners))
                col = col.WherePasses(BoundingBoxIntersectsFilter(Outline(omin, omax)))
        except Exception:
            continue
        for e in col:
            if len(out) >= MAX_LINK_ENTRIES:
                STATS['link_capped'] = True
                return out
            try:
                cat = e.Category
                if cat is None or cat.CategoryType != CategoryType.Model:
                    continue
                if int(eid_int(cat.Id)) == LINK_CAT or e.ViewSpecific:
                    continue
                if wanted is not None and link_family_name(e, ld, fcache) not in wanted:
                    continue
                bb = e.get_BoundingBox(None)
            except Exception:
                continue
            if bb is None:
                continue
            mn, mx = _bb_to_host(bb, xf)
            out.append(Entry(e, mn, mx, li, xf))
    return out


def is_related(a, b, source_doc=None):
    try:
        if isinstance(a, FamilyInstance):
            if a.Host is not None and a.Host.Id == b.Id:
                return True
            if a.SuperComponent is not None and a.SuperComponent.Id == b.Id:
                return True
        if isinstance(b, FamilyInstance):
            if b.Host is not None and b.Host.Id == a.Id:
                return True
            if b.SuperComponent is not None and b.SuperComponent.Id == a.Id:
                return True
        if JoinGeometryUtils.AreElementsJoined(source_doc or doc, a, b):
            return True
    except Exception:
        pass
    return False


# --------------------------------------------------------------------------
# result model
# --------------------------------------------------------------------------
class Clash(object):
    def __init__(self, ent_a, ent_b, vol_ft3, mn, mx):
        ea, eb = ent_a.el, ent_b.el
        # ids are kept (not elements) so stale references can never crash
        self.refA = (ent_a.link.Id if ent_a.link is not None else None, ea.Id)
        self.refB = (ent_b.link.Id if ent_b.link is not None else None, eb.Id)
        self.ea = ent_a.link.Id if ent_a.link is not None else ea.Id
        self.eb = ent_b.link.Id if ent_b.link is not None else eb.Id
        self.uidA = ent_a.uid
        self.uidB = ent_b.uid
        self.linkA = ent_a.link is not None
        self.linkB = ent_b.link is not None
        self.IdA = eid_int(ea.Id)
        self.IdB = eid_int(eb.Id)
        # Walls, rebar and connections in the same assembly form one panel
        # review group even when the test uses categories rather than Assemblies.
        panel = ea
        try:
            if not isinstance(ea, AssemblyInstance) and ea.AssemblyInstanceId != ElementId.InvalidElementId:
                panel = ea.Document.GetElement(ea.AssemblyInstanceId) or ea
        except Exception:
            pass
        self.PanelKey = u'{0}:{1}'.format(ent_a.uid[0], eid_int(panel.Id))
        panel_name = ename(panel) if isinstance(panel, AssemblyInstance) else label_of(ea)
        if self.linkA:
            panel_name = u'[{0}] {1}'.format(ename(ent_a.link), panel_name)
        self.PanelLabel = u'{0} [Id {1}]'.format(panel_name, eid_int(panel.Id))
        self.CatA = cat_of(ea)
        self.CatB = cat_of(eb)
        self.Title = u'{0} {1} {2}'.format(self.CatA, TIMES, self.CatB)
        self.LabelA = label_of(ea)
        self.LabelB = label_of(eb)
        if self.linkA:
            self.LabelA = u'[{0}] {1}'.format(ename(ent_a.link), self.LabelA)
        if self.linkB:
            self.LabelB = u'[{0}] {1}'.format(ename(ent_b.link), self.LabelB)
        self.Level = level_of(ea) or level_of(eb)
        self.Volume = vol_ft3 * FT3_TO_CM3
        self.VolumeText = u'{0:.1f}'.format(self.Volume)
        self.mn = mn
        self.mx = mx
        ka = (ent_a.link.UniqueId + u':' if ent_a.link is not None else u'') + ea.UniqueId
        kb = (ent_b.link.UniqueId + u':' if ent_b.link is not None else u'') + eb.UniqueId
        self.Key = u'|'.join(sorted([ka, kb]))
        self.Status = u'Active'
        self.SessionView = None
        self.Crop = None
        self.ShowA = True
        self.ShowB = True
        review_utils.apply_record(self, None)
        self.Id = u''


# --------------------------------------------------------------------------
# external-event job runner (modeless window -> Revit API context)
# --------------------------------------------------------------------------
class Runner(IExternalEventHandler):
    """Runs generator 'jobs' in short slices. A job yields to hand control
    back; the runner re-raises the event until every job is finished, so the
    UI keeps processing input between slices."""

    def __init__(self):
        self.jobs = []
        self.event = None

    def Execute(self, uiapp):
        t0 = time.time()
        try:
            while self.jobs and (time.time() - t0) < SLICE_S:
                job = self.jobs[0]
                try:
                    next(job)
                except StopIteration:
                    self.jobs.pop(0)
                except Exception as ex:
                    self.jobs.pop(0)
                    logger.error('Clash Detective job failed: {0}'.format(ex))
                    try:
                        forms.alert('Action failed:\n{0}'.format(ex), title='Clash Detective')
                    except Exception:
                        pass
        finally:
            if self.jobs and self.event is not None:
                try:
                    self.event.Raise()
                except Exception:
                    pass

    def GetName(self):
        return 'ClashDetectiveRunner'

    def post(self, job):
        self.jobs.append(job)
        if self.event is not None:
            self.event.Raise()


def once(fn):
    """Wrap a plain function as a one-step job."""
    def gen():
        fn()
        return
        yield
    return gen()


# --------------------------------------------------------------------------
# startup scan (runs in a valid API context)
# --------------------------------------------------------------------------
def _has_geometry_hint(col):
    n = 0
    for e in col:
        n += 1
        try:
            if e.ViewSpecific:
                return False
            if e.get_BoundingBox(None) is not None:
                return True
        except Exception:
            pass
        if n >= 8:
            break
    return False


def scan_categories():
    out = []
    cats = [c for c in doc.Settings.Categories]
    with forms.ProgressBar(title='Scanning model categories... ({value} of {max_value})',
                           cancellable=False) as pb:
        for i, c in enumerate(cats):
            pb.update_progress(i, len(cats))
            try:
                if c.CategoryType != CategoryType.Model or not c.AllowsBoundParameters:
                    continue
                ci = int(eid_int(c.Id))
                if ci in SKIP_CATS:
                    continue
                bic = Enum.ToObject(BuiltInCategory, ci)
                col = (FilteredElementCollector(doc).OfCategory(bic)
                       .WhereElementIsNotElementType())
                n = col.GetElementCount()
                if not n:
                    continue
                if ci != LINK_CAT and not _has_geometry_hint(col):
                    continue
            except Exception:
                continue
            out.append((c.Name, c.Id, n))
    preset_ids = set()
    for _, a_names, b_names in PRESETS:
        preset_ids.update(category_ints(a_names + b_names))
    rows = dict((eid_int(cid), [name, cid, n]) for name, cid, n in out)
    seen = set()
    for li in FilteredElementCollector(doc).OfClass(RevitLinkInstance):
        ld = li.GetLinkDocument()
        if ld is None or ld in seen:
            continue
        seen.add(ld)
        flt = ElementMulticategoryFilter(List[ElementId]([ElementId(i) for i in preset_ids]))
        for e in FilteredElementCollector(ld).WherePasses(flt).WhereElementIsNotElementType():
            cat = e.Category
            if cat is None or e.ViewSpecific or cat.CategoryType != CategoryType.Model:
                continue
            ci = eid_int(cat.Id)
            if ci in rows:
                rows[ci][2] += 1
            else:
                rows[ci] = [cat.Name, ElementId(ci), 1]
    out = [tuple(row) for row in rows.values()]
    out.sort(key=lambda t: t[0].lower())
    return out


# --------------------------------------------------------------------------
# embedded 3D viewer (WPF 3D, plain numbers only)
# --------------------------------------------------------------------------
class Viewer(object):
    FOV = 45.0

    def __init__(self, win):
        self.win = win
        self.vp = win.vp
        self.host = win.vp_host
        self.origin = (0.0, 0.0, 0.0)
        self.az = math.radians(-50.0)
        self.el = math.radians(30.0)
        self.dist = 100.0
        self.target = [0.0, 0.0, 0.0]      # relative to origin
        self.scene_bounds = None           # absolute (lo, hi)
        self.clash_center = None           # absolute
        self.clash_radius = 5.0
        self.ghost_model = None
        self.active_key = self.active_raw = None
        self.cropped = False
        self.ghost_on = True
        self.show_a = self.show_b = True
        self.pair_models = (None, None)
        self.overlap_model = self.edge_model = None
        self.isolate = False
        self.drag = None

        self.cam = PerspectiveCamera()
        self.cam.FieldOfView = self.FOV
        self.vp.Camera = self.cam

        lights = Model3DGroup()
        lights.Children.Add(AmbientLight(WColor.FromArgb(255, 105, 105, 110)))
        for (dx, dy, dz), lv in (((-0.4, -0.6, -0.7), 190), ((0.6, 0.4, 0.3), 110),
                                 ((0.1, 0.2, 1.0), 80)):
            lights.Children.Add(DirectionalLight(WColor.FromArgb(255, lv, lv, lv),
                                                 Vector3D(dx, dy, dz)))
        vis_lights = ModelVisual3D()
        vis_lights.Content = lights
        self.vis_pair = ModelVisual3D()     # opaque clash pair
        self.vis_over = ModelVisual3D()     # overlap box + section edges
        self.vis_ghost = ModelVisual3D()    # translucent context (drawn last)
        for v in (vis_lights, self.vis_pair, self.vis_over, self.vis_ghost):
            self.vp.Children.Add(v)
        self._apply_cam()

    # ---- model building ----------------------------------------------------
    def _mk(self, vx, ix, rgb, alpha, emissive=False):
        if not ix or not vx:
            return None
        o = self.origin
        pts = List[Point3D]()
        for k in range(0, len(vx), 3):
            pts.Add(Point3D(vx[k] - o[0], vx[k + 1] - o[1], vx[k + 2] - o[2]))
        g = MeshGeometry3D()
        g.Positions = Point3DCollection(pts)
        g.TriangleIndices = Int32Collection(Array[Int32](ix))
        br = SolidColorBrush(WColor.FromArgb(int(alpha), int(rgb[0]), int(rgb[1]), int(rgb[2])))
        mat = MaterialGroup()
        mat.Children.Add(DiffuseMaterial(br))
        if emissive:
            mat.Children.Add(EmissiveMaterial(SolidColorBrush(
                WColor.FromArgb(255, int(rgb[0]) // 3, int(rgb[1]) // 3, int(rgb[2]) // 3))))
        gm = GeometryModel3D(g, mat)
        gm.BackMaterial = mat               # double sided: winding is not guaranteed
        try:
            gm.Freeze()
        except Exception:
            pass
        return gm

    def set_origin(self, o):
        self.origin = (float(o[0]), float(o[1]), float(o[2]))

    def set_ghost(self, vx, ix):
        self.ghost_model = self._mk(vx, ix, (165, 170, 182), 46)
        b = vbounds(vx)
        self.scene_bounds = union_bounds(self.scene_bounds, b)
        self._refresh_ghost()

    def clear_ghost(self):
        self.ghost_model = None
        self.vis_ghost.Content = None

    def _refresh_ghost(self):
        if (self.ghost_model is not None and self.ghost_on and not self.isolate and not self.cropped
                and self.show_a and self.show_b):
            g = Model3DGroup()
            g.Children.Add(self.ghost_model)
            self.vis_ghost.Content = g
        else:
            self.vis_ghost.Content = None

    def toggle_ghost(self):
        self.ghost_on = not self.ghost_on
        self._refresh_ghost()
        return self.ghost_on

    def toggle_isolate(self):
        self.isolate = not self.isolate
        self._refresh_ghost()
        if self.isolate:
            self.zoom_clash()
        return self.isolate

    def build_pair(self, va, ia, vb, ib):
        """-> (modelA, modelB, bounds) built from flat mesh lists."""
        return (self._mk(va, ia, (255, 140, 0), 160, False),
                self._mk(vb, ib, (61, 156, 255), 255, True),
                union_bounds(vbounds(va), vbounds(vb)))

    def show_pair(self, c, raw, margin_ft, keep_camera=False):
        va, ia, vb, ib = raw
        clo, chi = crop_bounds(c, margin_ft)
        va, ia = clip_mesh(va, ia, clo, chi)
        vb, ib = clip_mesh(vb, ib, clo, chi)
        if c.Crop and (not ia or not ib):
            return False
        ma, mb, pb = self.build_pair(va, ia, vb, ib)
        self.active_key, self.active_raw = c.Key, raw
        self.cropped = bool(c.Crop)
        self.pair_models = (ma, mb)

        vx, ix = [], []
        add_box(vx, ix, c.mn, c.mx)
        red = self._mk(vx, ix, (255, 50, 50), 150)
        lo, hi = clo, chi
        size = max(hi[i] - lo[i] for i in range(3))
        vx2, ix2 = [], []
        add_edges(vx2, ix2, lo, hi, max(size * 0.0010, 0.0010))
        edges = self._mk(vx2, ix2, (140, 200, 255), 255, True)
        self.overlap_model = red
        self.edge_model = edges
        self.set_pair_visibility(c.ShowA, c.ShowB)

        self.clash_center = tuple((c.mn[i] + c.mx[i]) * 0.5 for i in range(3))
        od = 0.5 * math.sqrt(sum((c.mx[i] - c.mn[i]) ** 2 for i in range(3)))
        pr = 5.0
        if pb is not None:
            pr = 0.5 * math.sqrt(sum((pb[1][i] - pb[0][i]) ** 2 for i in range(3)))
        self.clash_radius = max(od * 4.0, min(pr, od * 12.0 + margin_ft), 0.5)
        self.box_limits = (clo, chi)
        if keep_camera:
            self.win._place_handles()
            return True
        self.az, self.el = html_snapshot.pair_angles(va, vb)
        self.zoom_clash()
        if self.win.chk_restore_view.IsChecked == True:
            self.restore_viewpoint(c.SessionView or c.Viewpoint)
        return True

    def capture_viewpoint(self):
        return {'az': self.az, 'el': self.el, 'distance': self.dist,
                'aspect': max(1., self.host.ActualWidth) / max(1., self.host.ActualHeight),
                'target': [self.target[i] + self.origin[i] for i in range(3)]}

    def restore_viewpoint(self, value):
        if not review_utils.valid_viewpoint(value):
            return False
        self.az = float(value['az'])
        self.el = max(math.radians(-89.5), min(math.radians(89.5), float(value['el'])))
        self.dist = max(0.01, float(value['distance']))
        self.target = self._rel(value['target'])
        self._apply_cam()
        return True

    def set_pair_visibility(self, show_a, show_b):
        """Update cached meshes without rebuilding geometry or moving the camera."""
        self.show_a, self.show_b = bool(show_a), bool(show_b)
        group = Model3DGroup()
        for shown, model in zip((self.show_b, self.show_a), self.pair_models[::-1]):
            if shown and model is not None:
                group.Children.Add(model)
        self.vis_pair.Content = group
        over = Model3DGroup()
        if self.show_a and self.show_b and self.overlap_model is not None:
            over.Children.Add(self.overlap_model)
        if (self.show_a or self.show_b) and self.edge_model is not None:
            over.Children.Add(self.edge_model)
        self.vis_over.Content = over
        # Context includes the clash elements too; suppress it when a set is hidden.
        self._refresh_ghost()

    def clear_pair(self):
        self.active_key = self.active_raw = None
        self.cropped = False
        self.pair_models = (None, None)
        self.overlap_model = self.edge_model = None
        self.vis_pair.Content = None
        self.vis_over.Content = None
        self.clash_center = None
        self.show_a = self.show_b = True
        self._refresh_ghost()

    # ---- camera ----------------------------------------------------------------
    def _rel(self, p):
        o = self.origin
        return [p[0] - o[0], p[1] - o[1], p[2] - o[2]]

    def _fit_dist(self, r):
        w = max(self.host.ActualWidth, 1.0)
        h = max(self.host.ActualHeight, 1.0)
        half_h = math.radians(self.FOV) / 2.0
        half_v = math.atan(math.tan(half_h) * h / w)
        return max(r, 0.01) / math.sin(min(half_h, half_v)) * 1.05

    def _apply_cam(self):
        d, right, up = camera_vectors(self.az, self.el)
        t = self.target
        dist = self.dist
        self.cam.Position = Point3D(t[0] + d[0] * dist, t[1] + d[1] * dist, t[2] + d[2] * dist)
        self.cam.LookDirection = Vector3D(-d[0] * dist, -d[1] * dist, -d[2] * dist)
        self.cam.UpDirection = Vector3D(0.0, 0.0, 1.0)
        sr = 50.0
        if self.scene_bounds is not None:
            lo, hi = self.scene_bounds
            sr = 0.5 * math.sqrt(sum((hi[i] - lo[i]) ** 2 for i in range(3)))
        self.cam.NearPlaneDistance = max(dist * 0.01, 0.01)
        self.cam.FarPlaneDistance = dist * 40.0 + sr * 6.0 + 100.0
        try:
            self.win.cube_sync(self.az, self.el)
            self.win._place_handles()
        except Exception:
            pass

    def zoom_clash(self):
        if self.clash_center is None:
            return
        self.target = self._rel(self.clash_center)
        self.dist = self._fit_dist(self.clash_radius)
        self._apply_cam()

    def fit_all(self):
        b = self.scene_bounds
        if b is None:
            if self.clash_center is not None:
                self.zoom_clash()
            return
        lo, hi = b
        c = [(lo[i] + hi[i]) * 0.5 for i in range(3)]
        r = 0.5 * math.sqrt(sum((hi[i] - lo[i]) ** 2 for i in range(3)))
        self.target = self._rel(c)
        self.dist = self._fit_dist(r)
        self._apply_cam()

    def preset(self, az_deg, el_deg):
        self.az = math.radians(az_deg)
        self.el = math.radians(el_deg)
        self._apply_cam()

    # ---- mouse ---------------------------------------------------------------------
    def on_down(self, args):
        p = args.GetPosition(self.host)
        shift = (Keyboard.Modifiers & ModifierKeys.Shift) == ModifierKeys.Shift
        if args.ChangedButton == MouseButton.Left and not shift:
            mode = 'orbit'
        else:
            mode = 'pan'
        self.drag = (mode, p.X, p.Y)
        self.host.CaptureMouse()

    def on_up(self, args):
        self.drag = None
        try:
            self.host.ReleaseMouseCapture()
        except Exception:
            pass

    def on_move(self, args):
        if self.drag is None:
            return
        p = args.GetPosition(self.host)
        mode, lx, ly = self.drag
        dx, dy = p.X - lx, p.Y - ly
        self.drag = (mode, p.X, p.Y)
        if mode == 'orbit':
            self.az -= dx * 0.008
            self.el = max(-1.5, min(1.5, self.el + dy * 0.008))
        else:
            w = max(self.host.ActualWidth, 1.0)
            k = 2.0 * self.dist * math.tan(math.radians(self.FOV) / 2.0) / w
            d, right, up = camera_vectors(self.az, self.el)
            for i in range(3):
                self.target[i] += (-right[i] * dx + up[i] * dy) * k
        self._apply_cam()

    def on_wheel(self, args):
        self.dist *= math.pow(0.88, args.Delta / 120.0)
        self.dist = max(0.05, min(1.0e6, self.dist))
        self._apply_cam()


# --------------------------------------------------------------------------
# window
# --------------------------------------------------------------------------
class ClashWindow(forms.WPFWindow):
    def __init__(self, xaml_path, cats, link_fams=None, links=None):
        self.coordination = coord.identify(doc)
        self._ready = False
        self._applying_preset = False
        self._sync_visibility = False
        self._refreshing_results = False
        self._editing_clash = None
        self._group_key = None
        self._group_mode = 1
        self.visible_clashes = []
        self._html_export_running = False
        self._html_export_cancel = False
        self.links = links or []
        self.link_sel = {'a': None, 'b': None}   # None = all links (else link-type ids)
        self.lnk_cb = {}
        self.lnk_pnl = {}
        self.lnk_btn = {}
        self.lnk_kids = {'a': [], 'b': []}
        self.chk_lf = []
        self._mini = None
        self.clashes = []
        self.state = {}
        self.chk_a = []
        self.chk_b = []
        self.last_override_ids = []
        self.cat_ids = {}
        self.cancel_flag = False
        self.model_cache = {}
        self.want_key = None
        self.state_file = None
        self.runner = Runner()
        self.runner.event = ExternalEvent.Create(self.runner)
        forms.WPFWindow.__init__(self, xaml_path)

        try:
            self.state_file = make_state_path()
        except Exception:
            self.state_file = None
        self._load_state()
        for name, cid, n in cats:
            ci = eid_int(cid)
            self.cat_ids[ci] = cid
            for lst, panel, side in ((self.chk_a, self.list_a, 'a'),
                                     (self.chk_b, self.list_b, 'b')):
                cb = CheckBox()
                cb.Content = u'{0}  ({1})'.format(name, n)
                cb.Tag = ci
                if ci == LINK_CAT and self.links:
                    outer = StackPanel()
                    outer.Tag = 'wrap'
                    row = StackPanel()
                    row.Orientation = Orientation.Horizontal
                    row.Tag = 'row'
                    pb_ = Button()
                    pb_.Content = u'+'
                    pb_.ToolTip = u'Choose which linked files to check (none ticked = all)'
                    pb_.Padding = Thickness(0, 0, 0, 0)
                    pb_.Margin = Thickness(0, 0, 2, 0)
                    pb_.Width = 20
                    pb_.Height = 20
                    pb_.VerticalAlignment = VerticalAlignment.Center
                    pb_.FontWeight = FontWeights.Bold
                    pb_.Click += self._mk_toggle(side)
                    row.Children.Add(pb_)
                    row.Children.Add(cb)
                    outer.Children.Add(row)
                    kids = StackPanel()
                    kids.Margin = Thickness(30, 0, 0, 4)
                    kids.Visibility = Visibility.Collapsed
                    kh = self._mk_kid_changed(side)
                    for lname, ltid in self.links:
                        kc = CheckBox()
                        kc.Content = lname
                        kc.Tag = ltid
                        kc.ToolTip = lname
                        kc.Checked += kh
                        kc.Unchecked += kh
                        kids.Children.Add(kc)
                        self.lnk_kids[side].append(kc)
                    outer.Children.Add(kids)
                    panel.Items.Add(outer)
                    self.lnk_cb[side] = (cb, cb.Content)
                    self.lnk_pnl[side] = kids
                    self.lnk_btn[side] = pb_
                else:
                    panel.Items.Add(cb)
                lst.append(cb)

        for title, fam, catname, n in (link_fams or []):
            cb = CheckBox()
            cb.Content = u'[{0}] {1}  ({2}, {3})'.format(title, fam, catname, n)
            cb.Tag = (title, fam)
            self.list_lf.Items.Add(cb)
            self.chk_lf.append(cb)

        self.cb_preset.Items.Add(u'Presets...')
        for p in PRESETS:
            self.cb_preset.Items.Add(p[0])
        self.cb_preset.SelectedIndex = 0
        self.viewer = Viewer(self)
        self._build_cube()
        self.Loaded += self.navigation_layout_changed
        self.SizeChanged += self.navigation_layout_changed
        from System import TimeSpan
        from System.Windows.Threading import DispatcherTimer
        self._crop_timer = DispatcherTimer()
        self._crop_timer.Interval = TimeSpan.FromMilliseconds(85)
        self._crop_timer.Tick += self._apply_crop
        self._crop_drag = self._pending_crop = None
        self._handles = [self.FindName('grip_' + str(i)) for i in range(6)]
        self.vp_host.SizeChanged += self._place_handles
        self.vp_host.LostMouseCapture += self._crop_capture_lost
        self.review_editor.Expanded += self.navigation_layout_changed
        self.review_editor.Collapsed += self.navigation_layout_changed
        self.btn_isolate.Opacity = 0.45
        self._size_source = None
        self._size_hook = None
        self.SourceInitialized += self._attach_size_hook
        module=imp.load_source('ba_overview_clash',os.path.join(
            os.path.dirname(os.path.dirname(__file__)),'ba_project_overview.py'))
        self.overview=module.Overview(self,globals(),False)
        self._ready = True
        self.refresh_grid()

    @safe
    def _attach_size_hook(self, sender, args):
        # A borderless WPF window otherwise maximizes to the entire monitor,
        # allowing the Windows taskbar to cover its bottom row of controls.
        hwnd = WindowInteropHelper(self).Handle
        self._size_source = HwndSource.FromHwnd(hwnd)
        self._size_hook = HwndSourceHook(self._window_size_message)
        self._size_source.AddHook(self._size_hook)

    def _window_size_message(self, hwnd, message, wparam, lparam, handled):
        try:
            if message == 0x0024:  # WM_GETMINMAXINFO; all coordinates are device pixels.
                screen = WinScreen.FromHandle(hwnd)
                work, monitor = screen.WorkingArea, screen.Bounds
                # MINMAXINFO: reserved POINT, max size POINT, max position POINT.
                Marshal.WriteInt32(lparam, 8, int(work.Width))
                Marshal.WriteInt32(lparam, 12, int(work.Height))
                Marshal.WriteInt32(lparam, 16, int(work.Left - monitor.Left))
                Marshal.WriteInt32(lparam, 20, int(work.Top - monitor.Top))
                handled.Value = True
        except Exception as ex:
            # Never allow a managed exception to escape a native message hook.
            logger.error('Clash Detective window sizing failed: {0}'.format(ex))
        return IntPtr.Zero

    # ---- lifecycle ------------------------------------------------------------
    @safe
    def window_closed(self, sender, args):
        self._crop_timer.Stop()
        self._html_export_cancel = True
        if self._store_review_edits():
            self._save_state()
        self.cancel_flag = True
        self._shutting = True
        try:
            if self._size_source is not None and self._size_hook is not None:
                self._size_source.RemoveHook(self._size_hook)
        except Exception:
            pass
        self._size_source = self._size_hook = None
        try:
            if self._mini is not None:
                self._mini.Close()
        except Exception:
            pass
        self._mini = None
        for j in list(self.runner.jobs):
            try:
                j.close()
            except Exception:
                pass
        del self.runner.jobs[:]
        self.model_cache.clear()
        try:
            self.viewer.clear_pair()
            self.viewer.clear_ghost()
        except Exception:
            pass
        if getattr(sys, '_clash_detective_win', None) is self:
            sys._clash_detective_win = None

    # ---- persistence of Resolved / Ignored status ------------------------------
    def _load_state(self):
        try:
            p = self.state_file
            if p and os.path.isfile(p):
                with open(p, 'r') as f:
                    self.state = json.load(f)
        except Exception:
            self.state = {}

    def _save_state(self):
        try:
            for c in self.clashes:
                record = review_utils.record_for(c)
                if not review_utils.has_review(record):
                    self.state.pop(c.Key, None)
                else:
                    self.state[c.Key] = record
            if self.state_file:
                # A failed write must not truncate the previous review history.
                temporary = self.state_file + '.tmp'
                with open(temporary, 'w') as f:
                    json.dump(self.state, f)
                if os.path.isfile(self.state_file):
                    File.Replace(temporary, self.state_file, self.state_file + '.bak')
                else:
                    File.Move(temporary, self.state_file)
            return True
        except Exception as ex:
            logger.warning('Could not save clash status: {0}'.format(ex))
            self.txt_summary.Text = u'Could not save review history: {0}'.format(ex)
            return False

    # ---- left panel ----------------------------------------------------------
    @staticmethod
    def _filter_checks(checks, text):
        text = (text or '').strip().lower()
        for cb in checks:
            show = (not text) or (text in u'{0}'.format(cb.Content).lower())
            tgt = cb
            try:
                par = cb.Parent
                if par is not None and getattr(par, 'Tag', None) == 'row':
                    tgt = par.Parent
            except Exception:
                pass
            tgt.Visibility = Visibility.Visible if show else Visibility.Collapsed

    @safe
    def search_a_changed(self, sender, args):
        if self._ready:
            self._filter_checks(self.chk_a, self.tb_search_a.Text)

    @safe
    def search_b_changed(self, sender, args):
        if self._ready:
            self._filter_checks(self.chk_b, self.tb_search_b.Text)

    def _mk_toggle(self, side):
        def handler(sender, args):
            try:
                pnl, btn = self.lnk_pnl[side], self.lnk_btn[side]
                if pnl.Visibility == Visibility.Visible:
                    pnl.Visibility = Visibility.Collapsed
                    btn.Content = u'+'
                else:
                    pnl.Visibility = Visibility.Visible
                    btn.Content = u'\u2212'
            except Exception as ex:
                logger.error('Clash Detective link list failed: {0}'.format(ex))
        return handler

    def _mk_kid_changed(self, side):
        def handler(sender, args):
            if self._applying_preset:
                return
            try:
                cb, base = self.lnk_cb[side]
                ids = set(k.Tag for k in self.lnk_kids[side] if k.IsChecked == True)
                if ids:
                    self.link_sel[side] = ids
                    cb.Content = u'{0}  -  {1} of {2} file(s)'.format(
                        base, len(ids), len(self.links))
                    cb.IsChecked = True
                else:
                    self.link_sel[side] = None
                    cb.Content = base
            except Exception as ex:
                logger.error('Clash Detective link select failed: {0}'.format(ex))
        return handler

    @safe
    def search_lf_changed(self, sender, args):
        if self._ready:
            self._filter_checks(self.chk_lf, self.tb_search_lf.Text)

    @safe
    def preset_changed(self, sender, args):
        if not self._ready:
            return
        idx = self.cb_preset.SelectedIndex
        if idx <= 0:
            return
        title, a_names, b_names = PRESETS[idx - 1]
        roles = PRESET_ROLES[idx - 1]
        host_role = model_discipline(doc.Title)
        summaries = []
        self._applying_preset = True
        try:
            self.tb_search_a.Text = self.tb_search_b.Text = self.tb_search_lf.Text = u''
            for cb in self.chk_lf:
                cb.IsChecked = False
            for side, names, role, checks in (('a', a_names, roles[0], self.chk_a),
                                               ('b', b_names, roles[1], self.chk_b)):
                wanted = category_ints(names)
                matching = set(tid for name, tid in self.links if model_discipline(name) == role)
                unknown = set(tid for name, tid in self.links if model_discipline(name) is None)
                chosen = matching or unknown
                include_host = host_role is None or host_role == role
                source = getattr(self, 'cb_source_' + side)
                source.SelectedIndex = (0 if chosen else 1) if include_host else 2
                getattr(self, 'chk_filter_links_' + side).IsChecked = True
                for kid in self.lnk_kids[side]:
                    kid.IsChecked = kid.Tag in chosen
                self.link_sel[side] = chosen if chosen else None
                for cb in checks:
                    cb.IsChecked = bool(chosen) if cb.Tag == LINK_CAT else cb.Tag in wanted
                if side in self.lnk_cb:
                    cb, base = self.lnk_cb[side]
                    cb.Content = (u'{0} - {1} of {2} file(s)'.format(
                        base, len(chosen), len(self.links)) if chosen else base)
                    cb.ToolTip = u'Linked elements are filtered by the checked categories above.'
                    self.lnk_pnl[side].Visibility = Visibility.Visible if chosen else Visibility.Collapsed
                    self.lnk_btn[side].Content = u'\u2212' if chosen else u'+'
                n = sum(1 for cb in checks if cb.IsChecked == True and cb.Tag != LINK_CAT)
                summaries.append(u'{0}: {1} ({2} categories; {3}{4} links)'.format(
                    side.upper(), role, n, u'host + ' if include_host else u'', len(chosen)))
        finally:
            self._applying_preset = False
        self.txt_preset_info.Text = u' | '.join(summaries)
        self.txt_summary.Text = title + u': selections replaced. Review sources and categories, then run.'

    @safe
    def header_drag(self, sender, args):
        if args.ClickCount == 2:
            self.header_maximize(sender, args)
        elif args.LeftButton == MouseButtonState.Pressed:
            self.DragMove()

    @safe
    def header_minimize(self, sender, args):
        self.WindowState = WindowState.Minimized

    @safe
    def header_maximize(self, sender, args):
        self.WindowState = (WindowState.Normal if self.WindowState == WindowState.Maximized
                            else WindowState.Maximized)

    @safe
    def header_close(self, sender, args):
        self.Close()

    # ---- progress / busy ----------------------------------------------------------
    def _busy(self, on):
        try:
            self.btn_run.IsEnabled = not on
            self.grp_progress.Visibility = Visibility.Visible if on else Visibility.Collapsed
            if not on:
                self.pb_run.Value = 0
                self.txt_progress.Text = u''
        except Exception:
            pass

    def _prog(self, frac, text):
        try:
            self.pb_run.Value = max(0.0, min(1.0, frac)) * 100.0
            self.txt_progress.Text = text
        except Exception:
            pass

    @safe
    def cancel_click(self, sender, args):
        self.cancel_flag = True
        self.txt_progress.Text = u'Cancelling...'

    # ---- run ----------------------------------------------------------------------
    @safe
    def run_click(self, sender, args):
        if self._html_export_running:
            self.txt_summary.Text = u'Finish or cancel the HTML export before running another clash test.'
            return
        if self._store_review_edits():
            self._save_state()
        a = [self.cat_ids[cb.Tag] for cb in self.chk_a if cb.IsChecked == True]
        b = [self.cat_ids[cb.Tag] for cb in self.chk_b if cb.IsChecked == True]
        lf = set(cb.Tag for cb in self.chk_lf if cb.IsChecked == True)
        # Explicit checks take priority, including checks hidden by another search.
        query = self.tb_search_lf.Text.strip().lower()
        if query and not lf:
            lf = set(cb.Tag for cb in self.chk_lf if query in unicode(cb.Content).lower())
            if not lf:
                self.txt_summary.Text = u'No matching linked families. Change or clear the family search.'
                return
        if lf and self.cb_source_b.SelectedIndex == 1:
            self.txt_summary.Text = u'Set B is host only. Enable links or clear the linked family selection.'
            return
        if not a or not (b or lf):
            forms.alert('Select at least one category in Set A and one category or '
                        'linked family in Set B.',
                        title='Clash Detective')
            return
        try:
            params = dict(
                cats_a=a, cats_b=b, lfams=lf,
                ids_a=self.link_sel['a'], ids_b=self.link_sel['b'],
                source_a=self.cb_source_a.SelectedIndex, source_b=self.cb_source_b.SelectedIndex,
                link_cats_a=(set(eid_int(c) for c in a if eid_int(c) != LINK_CAT)
                             if self.chk_filter_links_a.IsChecked == True else None),
                link_cats_b=(set(eid_int(c) for c in b if eid_int(c) != LINK_CAT)
                             if self.chk_filter_links_b.IsChecked == True else None),
                min_vol=float(self.tb_vol.Text) * CM3_TO_FT3,
                pad=float(self.tb_pad.Text) * MM_TO_FT,
                skip_related=(self.chk_skip_related.IsChecked == True),
                context=(self.chk_context.IsChecked == True))
        except ValueError:
            forms.alert('Volume and padding must be numbers.', title='Clash Detective')
            return
        self.cancel_flag = False
        self._busy(True)
        self.txt_summary.Text = u'Running...'
        self.runner.post(self._job_run(params))

    def _job_run(self, p):
        t0 = time.time()
        STATS.clear()
        try:
            if not doc_ok():
                return
            self._prog(0.0, u'Collecting elements...')
            yield
            ents_a = collect_host_entries(p['cats_a']) if p['source_a'] != 2 else []
            yield
            ents_b = collect_host_entries(p['cats_b']) if p['source_b'] != 2 and not p['lfams'] else []
            a_links = (p['source_a'] != 1 and any(eid_int(c) == LINK_CAT for c in p['cats_a']))
            b_all = any(eid_int(c) == LINK_CAT for c in p['cats_b'])
            b_links = p['source_b'] != 1 and (b_all or bool(p['lfams']))
            if a_links:
                self._prog(0.02, u'Reading linked models (Set A)...')
                yield
                ents_a += collect_link_entries(union_box(ents_b), p['pad'], True, None,
                                               p['ids_a'], p['link_cats_a'])
            if b_links:
                self._prog(0.04, u'Reading linked models (Set B)...')
                yield
                ents_b += collect_link_entries(union_box(ents_a), p['pad'], b_all, p['lfams'],
                                               p['ids_b'] if b_all else None,
                                               (p['link_cats_b'] or None) if p['lfams'] else p['link_cats_b'])
            if p['lfams']:
                self.txt_summary.Text = u'Set B limited to {0} linked family rows, {1} candidates.'.format(
                    len(p['lfams']), len(ents_b))
            if not ents_a or not ents_b:
                self.txt_summary.Text = (u'No elements found in Set {0}. Review source, '
                                         u'categories and loaded link selections.').format(
                                             u'A' if not ents_a else u'B')
                return

            grid = Grid(20.0)
            for i, eb in enumerate(ents_b):
                grid.add(i, eb)

            cache = {}
            seen = set()
            results = []
            pairs = 0
            failed = 0
            capped = False
            total = max(len(ents_a), 1)
            for i, ea in enumerate(ents_a):
                if self.cancel_flag or capped or not doc_ok():
                    break
                if i % 4 == 0:
                    self._prog(0.05 + 0.55 * (float(i) / total),
                               u'Testing {0} of {1} elements  |  {2} clashes'.format(
                                   i, len(ents_a), len(results)))
                yield
                for j in grid.query(ea, p['pad']):
                    eb = ents_b[j]
                    if ea.uid == eb.uid:
                        continue
                    key = (ea.uid, eb.uid) if ea.uid < eb.uid else (eb.uid, ea.uid)
                    if key in seen:
                        continue
                    seen.add(key)
                    if not boxes_overlap(ea, eb, p['pad']):
                        continue
                    if ((ea.mem and eb.link is None and eb.id in ea.mem)
                            or (eb.mem and ea.link is None and ea.id in eb.mem)):
                        continue            # element inside the assembly it is tested against
                    same_doc = (ea.link is None and eb.link is None) or (
                        ea.link is not None and eb.link is not None and ea.link.Id == eb.link.Id)
                    if (p['skip_related'] and same_doc and is_related(ea.el, eb.el,
                            ea.link.GetLinkDocument() if ea.link is not None else doc)):
                        continue
                    if len(cache) > CACHE_LIMIT:    # nothing is in use here: safe to evict
                        for sl in cache.values():
                            release(sl)
                        cache.clear()
                    sa = cache.get(ea.uid)
                    if sa is None:
                        sa = get_solids(ea, _OPTS_MED)
                        cache[ea.uid] = sa
                    sb = cache.get(eb.uid)
                    if sb is None:
                        sb = get_solids(eb, _OPTS_MED)
                        cache[eb.uid] = sb
                    if not sa or not sb:
                        continue
                    pairs += 1
                    if pairs > MAX_PAIRS:
                        capped = True
                        break
                    vol, mn, mx, bad = intersect_solids(sa, sb)
                    failed += bad
                    if vol >= p['min_vol'] and mn is not None:
                        results.append(Clash(ea, eb, vol, mn, mx))
                    yield
            for sl in cache.values():
                release(sl)
            cache.clear()

            results.sort(key=lambda c: (c.Title, c.Level, c.IdA, c.IdB))
            reopened = 0
            for n, c in enumerate(results, 1):
                c.Id = u'C-{0:03d}'.format(n)
                if review_utils.restore_detected_clash(c, self.state.get(c.Key)):
                    reopened += 1
            self.overview.refresh(True)
            self.clashes = results
            if reopened:
                self._save_state()
            self.model_cache.clear()
            self.viewer.clear_pair()
            self.viewer.clear_ghost()
            self.viewer.scene_bounds = None
            self.refresh_grid(auto_select=False)

            msg = u'{0} clashes | {1} pairs tested | {2:.1f} s'.format(
                len(results), pairs, time.time() - t0)
            if reopened:
                msg += u' | {0} previously resolved clashes detected again and reopened'.format(reopened)
            if self.cancel_flag:
                msg += u' | CANCELLED (partial results)'
            if p['lfams']:
                msg += u' | Set B restricted to {0} linked family rows'.format(len(p['lfams']))
            if capped:
                msg += u' | stopped at {0} pairs (limit)'.format(MAX_PAIRS)
            if failed:
                msg += u' | {0} boolean ops failed (bad geometry), skipped'.format(failed)
            if STATS.get('complex'):
                msg += u' | {0} over-complex solids skipped'.format(STATS['complex'])
            if STATS.get('unloaded'):
                msg += u' | {0} unloaded link(s) ignored'.format(STATS['unloaded'])
            if STATS.get('link_capped'):
                msg += u' | link element limit reached'
            self.txt_summary.Text = msg

            if results:
                # shared origin keeps WPF 3D coordinates small and precise
                lo = [min(c.mn[i] for c in results) for i in range(3)]
                hi = [max(c.mx[i] for c in results) for i in range(3)]
                self.viewer.set_origin([(lo[i] + hi[i]) * 0.5 for i in range(3)])
                self.viewer.scene_bounds = (tuple(lo), tuple(hi))

            if results and p['context'] and not self.cancel_flag and doc_ok():
                involved = set()
                for c in results:
                    involved.add(c.uidA)
                    involved.add(c.uidB)
                first = [e for e in ents_a + ents_b if e.uid in involved]
                rest = [e for e in ents_a + ents_b if e.uid not in involved]
                order = []
                done = set()
                for e in first + rest:
                    if e.uid not in done:
                        done.add(e.uid)
                        order.append(e)
                vx, ix = [], []
                trunc = False
                for k, ent in enumerate(order):
                    if self.cancel_flag or not doc_ok():
                        break
                    if k % 5 == 0:
                        self._prog(0.6 + 0.38 * (float(k) / max(len(order), 1)),
                                   u'Building 3D view... {0} of {1}'.format(k, len(order)))
                    yield
                    sols = get_solids(ent, _OPTS_MED)
                    for s, lo_, hi_, own in sols:
                        tri_solid(s, 0.12, vx, ix, 0)
                    release(sols)
                    if len(ix) // 3 >= CONTEXT_MAX_TRI:
                        trunc = True
                        break
                self._prog(0.99, u'Creating viewer geometry...')
                yield
                self.viewer.set_ghost(vx, ix)
                if trunc:
                    self.txt_summary.Text += u' | ghost model truncated to {0:,} triangles'.format(
                        CONTEXT_MAX_TRI)
            if self.dg.SelectedItem is None:
                self.viewer.fit_all()
            if self.visible_clashes:
                self.txt_empty.Visibility = Visibility.Collapsed
                self.dg.SelectedIndex = 0       # shows the first clash in the viewer
        except Exception as ex:
            logger.error('Clash run failed: {0}'.format(ex))
            self.txt_summary.Text = u'Run failed: {0}'.format(ex)
        finally:
            self._busy(False)

    # ---- results --------------------------------------------------------------------
    @safe
    def filter_changed(self, sender, args):
        if self._ready and not self._refreshing_results:
            self.refresh_grid()

    def _wanted_status(self):
        idx = self.cb_filter.SelectedIndex
        statuses = [None, u'Active', u'Resolved', u'Ignored', u'Reviewed']
        return statuses[idx if 0 <= idx < len(statuses) else 0]

    def refresh_grid(self, auto_select=True):
        if self._refreshing_results:
            return
        if self._store_review_edits():
            self._save_state()
        old = self.dg.SelectedItem
        old_key = old.Key if old is not None else None
        old_index = max(0, self.dg.SelectedIndex)
        self._refreshing_results = True
        try:
            mode = max(0, self.cb_group_by.SelectedIndex)
            if mode != self._group_mode:
                self._group_key = None
            self._group_mode = mode
            rows = review_utils.base_rows(self.clashes, self._wanted_status(), self.tb_result_search.Text)
            groups = review_utils.groups_for(rows, mode)
            if not any(g['key'] == self._group_key for g in groups):
                self._group_key = None
            self.cb_group.Items.Clear()
            item = ComboBoxItem()
            item.Content = u'All groups ({0} clashes)'.format(len(rows))
            item.Tag = None
            self.cb_group.Items.Add(item)
            selected = 0
            for g in groups:
                item = ComboBoxItem()
                item.Content = u'{0}  ({1})'.format(g['label'], g['count'])
                item.ToolTip = item.Content
                item.Tag = g['key']
                self.cb_group.Items.Add(item)
                if g['key'] == self._group_key:
                    selected = self.cb_group.Items.Count - 1
            self.cb_group.SelectedIndex = selected
            self.cb_group.IsEnabled = bool(groups)
            items = review_utils.visible_rows(rows, mode, self._group_key, self.cb_sort.SelectedIndex)
            self.visible_clashes = items
            self.overview.refresh()
            self.dg.ItemsSource = None
            self.dg.ItemsSource = items
            counts = [u'{0}: {1}'.format(status, sum(1 for c in self.clashes if c.Status == status))
                      for status in review_utils.STATUSES]
            self.txt_counts.Text = u'{0}/{1} shown | '.format(len(items), len(self.clashes)) + u' | '.join(counts)
        finally:
            self._refreshing_results = False
        if not auto_select:
            self.dg_sel_changed(None, None)
            return
        chosen = next((c for c in items if c.Key == old_key), None)
        if chosen is not None:
            self.dg.SelectedItem = chosen
        elif items:
            self.dg.SelectedIndex = min(old_index, len(items) - 1)
        else:
            self.dg_sel_changed(None, None)

    @safe
    def group_changed(self, sender, args):
        if not self._ready or self._refreshing_results:
            return
        item = self.cb_group.SelectedItem
        self._group_key = item.Tag if item is not None else None
        self.refresh_grid()

    def _store_review_edits(self):
        c = self._editing_clash
        if c is None:
            return False
        if self.viewer.active_key == c.Key and self.chk_restore_view.IsChecked:
            c.SessionView = self.viewer.capture_viewpoint()
        owner = self.tb_review_owner.Text.strip()
        comment = self.tb_review_comment.Text.strip()
        changed = (owner != c.Owner or comment != c.Comment)
        c.Owner, c.Comment = owner, comment
        review_utils.update_summary(c)
        return changed

    @safe
    def save_review_click(self, sender, args):
        if self.dg.SelectedItem is None:
            return
        self._store_review_edits()
        if self._save_state():
            self.refresh_grid()
            self.txt_summary.Text = u'Review details saved for this clash.'

    @safe
    def save_view_click(self, sender, args):
        c = self.dg.SelectedItem
        if c is None or self.viewer.clash_center is None:
            return
        self._store_review_edits()
        c.Viewpoint = c.SessionView = self.viewer.capture_viewpoint()
        if self._save_state():
            self.txt_summary.Text = u'Camera saved. It will be restored when you return to this clash.'

    @safe
    def load_view_click(self, sender, args):
        c = self.dg.SelectedItem
        if c is not None and self.viewer.active_key == c.Key and not self.viewer.restore_viewpoint(c.Viewpoint):
            self.txt_summary.Text = u'No saved camera for this clash. Orbit to the desired view and click Save camera.'

    def _move_review(self, step):
        count = self.dg.Items.Count
        if count:
            index = self.dg.SelectedIndex
            self.dg.SelectedIndex = max(0, min(count - 1, (index if index >= 0 else 0) + step))
            self.dg.ScrollIntoView(self.dg.SelectedItem)

    @safe
    def previous_click(self, sender, args):
        self._move_review(-1)

    @safe
    def next_click(self, sender, args):
        self._move_review(1)

    @safe
    def select_group_click(self, sender, args):
        self.dg.SelectAll()

    @safe
    def reviewed_next_click(self, sender, args):
        c = self.dg.SelectedItem
        if c is None:
            return
        before = list(self.visible_clashes)
        index = before.index(c)
        next_key = before[index + 1].Key if index + 1 < len(before) else None
        self._set_status(u'Reviewed', [c])
        following = next((x for x in self.visible_clashes if x.Key == next_key), None)
        if following is not None:
            self.dg.SelectedItem = following
            self.dg.ScrollIntoView(following)

    def _selected(self):
        return [c for c in self.dg.SelectedItems]

    def _set_status(self, status, items=None):
        sel = self._selected() if items is None else items
        if not sel:
            return
        self._store_review_edits()
        for c in sel:
            c.Status = status
        self._save_state()
        self.refresh_grid()

    @safe
    def resolve_click(self, sender, args):
        self._set_status(u'Resolved')

    @safe
    def ignore_click(self, sender, args):
        self._set_status(u'Ignored')

    @safe
    def reactivate_click(self, sender, args):
        self._set_status(u'Active')

    @safe
    def reviewed_click(self, sender, args):
        self._set_status(u'Reviewed')

    # ---- selection -> embedded viewer ----------------------------------------------
    def _load_crop(self, c):
        self._finish_crop(False)
        self.edit_box.IsChecked = False
        self.edit_box.IsEnabled = self.reset_box.IsEnabled = c is not None
        self.crop_layer.Visibility = Visibility.Collapsed

    @safe
    def edit_box_click(self, sender, args):
        v = self.viewer
        c = self.dg.SelectedItem
        if not self.edit_box.IsChecked or c is None or v.active_key != c.Key:
            self._load_crop(c)
            return
        # Fit the whole section box between the floating side panels.
        lo, hi = v.box_limits
        center = [(lo[i]+hi[i])*0.5 for i in range(3)]
        radius = max(0.01, 0.5*math.sqrt(sum((hi[i]-lo[i])**2 for i in range(3))))
        w, h = self.vp_host.ActualWidth, self.vp_host.ActualHeight
        left = self.pnl_left.ActualWidth if self.pnl_left.Visibility == Visibility.Visible else 0.
        right = self.pnl_right.ActualWidth if self.pnl_right.Visibility == Visibility.Visible else 0.
        available = max(100., min(w-left-right-90., h-270.))
        focal = w / (2.*math.tan(math.radians(v.FOV)*0.5))
        v.dist = radius * math.sqrt(1. + (2.*focal/available)**2)
        v.target = v._rel(center)
        _, side, up = camera_vectors(v.az, v.el)
        for i in range(3):
            v.target[i] += ((right-left)*0.5*side[i]+45.*up[i])*v.dist/max(1., focal)
        self.crop_layer.Visibility = Visibility.Visible
        v._apply_cam()

    def _face_projection(self, n):
        # Screen position and perspective derivative per foot along the outward normal.
        v = self.viewer
        lo, hi = v.box_limits
        axis, sign = n//2, (1. if n%2 else -1.)
        face = [(lo[i]+hi[i])*0.5 for i in range(3)]
        face[axis] = (hi if sign > 0 else lo)[axis]
        p = [face[i]-v.origin[i]-v.target[i] for i in range(3)]
        d, right, up = camera_vectors(v.az, v.el)
        z = v.dist - sum(p[i]*d[i] for i in range(3))
        if z <= v.cam.NearPlaneDistance:
            return None
        w, h = self.vp_host.ActualWidth, self.vp_host.ActualHeight
        scale = w / (2.*z*math.tan(math.radians(v.FOV)*0.5))
        x = scale*sum(p[i]*right[i] for i in range(3))
        y = -scale*sum(p[i]*up[i] for i in range(3))
        k = sign*d[axis]/z
        dx, dy = sign*scale*right[axis]+x*k, -sign*scale*up[axis]+y*k
        if math.hypot(dx, dy) < 0.16*scale:
            # Looking down an axis, use separated vertical grips for near/far.
            x += sign*20.
            dx, dy, k = 0., -sign*scale, 0.
        return w*0.5+x, h*0.5+y, dx, dy, k

    @safe
    def _place_handles(self, *args):
        if not self.edit_box.IsChecked or self.viewer.active_key is None:
            return
        used = []
        for n, handle in enumerate(self._handles):
            proj = self._face_projection(n)
            if proj is None:
                handle.Visibility = Visibility.Collapsed
                continue
            x, y, dx, dy, k = proj
            angle = math.atan2(dy, dx)
            for step in range(6):
                if all(math.hypot(x-a,y-b) >= 31. for a,b in used):
                    break
                x += 33.*math.cos(angle)
                y += 33.*math.sin(angle)
            used.append((x,y))
            handle.Visibility = Visibility.Visible
            handle.RenderTransform.Angle = math.degrees(angle)
            Canvas.SetLeft(handle, x-15.)
            Canvas.SetTop(handle, y-15.)

    @safe
    def grip_down(self, sender, args):
        args.Handled = True
        c = self.dg.SelectedItem
        if c is None or c.Key != self.viewer.active_key or self.viewer.drag is not None:
            return
        n = int(sender.Tag)
        proj = self._face_projection(n)
        if proj is None or not self.vp_host.CaptureMouse():
            return
        lo, hi = self.viewer.box_limits
        offsets = [value for i in range(3) for value in (c.mn[i]-lo[i], hi[i]-c.mx[i])]
        self._crop_drag = (n, args.GetPosition(self.vp_host), proj, offsets)
        self._move_face(args.GetPosition(self.vp_host))

    def _move_face(self, point):
        n, start, proj, base = self._crop_drag
        x, y, dx, dy, k = proj
        travel = ((point.X-start.X)*dx+(point.Y-start.Y)*dy)/max(1.e-10, dx*dx+dy*dy)
        # Invert perspective from the original press, independent of render rate.
        value = max(0., base[n]+travel/max(0.05, 1.+k*travel))
        offsets = list(base)
        offsets[n] = round(value/MM_TO_FT)*MM_TO_FT
        self.crop_readout.Text = u'{0}   {1:.0f} mm'.format(('-X','+X','-Y','+Y','-Z','+Z')[n], offsets[n]/MM_TO_FT)
        self.crop_readout.Visibility = Visibility.Visible
        Canvas.SetLeft(self.crop_readout, max(0., min(point.X+18., self.vp_host.ActualWidth-125.)))
        Canvas.SetTop(self.crop_readout, max(0., point.Y-38.))
        if abs(travel) > 1.e-7 or self._pending_crop is not None or self.dg.SelectedItem.Crop:
            self._pending_crop = offsets
            if not self._crop_timer.IsEnabled:
                self._crop_timer.Start()

    @safe
    def _apply_crop(self, sender, args):
        self._crop_timer.Stop()
        values, self._pending_crop = self._pending_crop, None
        if values is not None:
            self._render_crop(values)

    @safe
    def _crop_capture_lost(self, sender, args):
        if self._crop_drag is not None:
            self._finish_crop()

    def _finish_crop(self, commit=True):
        self._crop_timer.Stop()
        if self._crop_drag is not None:
            self._crop_drag = None
            self.crop_readout.Visibility = Visibility.Collapsed
            self.vp_host.ReleaseMouseCapture()
            if commit:
                self._apply_crop(None, None)
        self._pending_crop = None

    @safe
    def reset_crop_click(self, sender, args):
        self._finish_crop(False)
        self._render_crop(None)
        if self.edit_box.IsChecked:
            self.edit_box_click(None, None)

    def _render_crop(self, offsets):
        c = self.dg.SelectedItem
        v = self.viewer
        if c is None or v.active_key != c.Key:
            return
        previous = c.Crop
        c.Crop = offsets
        try:
            if v.show_pair(c, v.active_raw, self._margin_ft(), keep_camera=True):
                return
        except Exception:
            c.Crop = previous
            raise
        c.Crop = previous
        self.txt_summary.Text = u'Crop would hide a clash element. Previous limits kept.'

    def _margin_ft(self):
        try:
            return max(0., float(self.tb_margin.Text)) * MM_TO_FT
        except ValueError:
            return 1000 * MM_TO_FT

    @safe
    def dg_sel_changed(self, sender, args):
        if not self._ready or self._refreshing_results:
            return
        if self._store_review_edits():
            self._save_state()
        c = self.dg.SelectedItem
        self._editing_clash = c
        self._load_crop(c)
        self.clash_info_card.Visibility = Visibility.Visible if c is not None else Visibility.Collapsed
        self.tb_review_owner.Text = c.Owner if c is not None else u''
        self.tb_review_comment.Text = c.Comment if c is not None else u''
        self.tb_review_owner.IsEnabled = c is not None
        self.tb_review_comment.IsEnabled = c is not None
        self.txt_position.Text = (u'{0} / {1}'.format(self.dg.SelectedIndex + 1, len(self.visible_clashes))
                                  if c is not None else u'0 / {0}'.format(len(self.visible_clashes)))
        self.chk_show_a.IsEnabled = c is not None
        self.chk_show_b.IsEnabled = c is not None
        if c is None:
            self.want_key = None
            self.viewer.clear_pair()
            self.txt_empty.Text = (u'No clashes selected. Check the status/search/group filters.'
                                   if self.clashes else u'Run a clash test, then select a clash to inspect it here.')
            self.txt_empty.Visibility = Visibility.Visible
            return
        self._sync_visibility = True
        try:
            self.chk_show_a.IsChecked = c.ShowA
            self.chk_show_b.IsChecked = c.ShowB
        finally:
            self._sync_visibility = False
        # Remove the previous pair while the new mesh is queued.
        self.viewer.clear_pair()
        self.viewer.set_pair_visibility(c.ShowA, c.ShowB)
        self.want_key = c.Key
        self.txt_info_title.Text = u'{0}  {1}   -   {2} cm\u00b3'.format(c.Id, c.Title, c.VolumeText)
        self.txt_info_a.Text = u'{0}   (Id {1})'.format(c.LabelA, c.IdA)
        self.txt_info_b.Text = u'{0}   (Id {1})'.format(c.LabelB, c.IdB)
        self.txt_empty.Visibility = Visibility.Collapsed
        models = self.model_cache.get(c.Key)
        if models is not None:
            self.viewer.show_pair(c, models, self._margin_ft())
        else:
            self.runner.post(self._job_mesh(c))

    @safe
    def pair_visibility_changed(self, sender, args):
        if not self._ready or self._sync_visibility:
            return
        c = self.dg.SelectedItem
        if c is None:
            return
        c.ShowA = bool(self.chk_show_a.IsChecked)
        c.ShowB = bool(self.chk_show_b.IsChecked)
        self.viewer.set_pair_visibility(c.ShowA, c.ShowB)

    def _job_mesh(self, c):
        yield
        try:
            if self.want_key != c.Key or not doc_ok():
                return
            ea, eb = fetch_entry(c.refA), fetch_entry(c.refB)
            if ea is None or eb is None:
                self.txt_summary.Text = u'An element of this clash no longer exists - re-run the test.'
                return
            va, ia, vb, ib = [], [], [], []
            for ent, vx, ix in ((ea, va, ia), (eb, vb, ib)):
                sols = get_solids(ent, _OPTS_FINE)
                for s, lo_, hi_, own in sols:
                    tri_solid(s, 0.35, vx, ix, PAIR_MAX_TRI)
                release(sols)
            raw = (va, ia, vb, ib)
            if len(self.model_cache) > 40:
                self.model_cache.clear()
            self.model_cache[c.Key] = raw
            if self.want_key == c.Key:
                self.viewer.show_pair(c, raw, self._margin_ft())
        except Exception as ex:
            logger.error('Clash mesh failed: {0}'.format(ex))
            self.txt_summary.Text = u'Could not build 3D preview: {0}'.format(ex)

    @safe
    def dg_dblclick(self, sender, args):
        if self.dg.SelectedItem is not None:
            self.viewer.zoom_clash()

    # ---- viewer mouse / toolbar --------------------------------------------------------
    @safe
    def vp_down(self, sender, args):
        if self._crop_drag is None:
            self.viewer.on_down(args)

    @safe
    def vp_up(self, sender, args):
        if self._crop_drag is not None:
            if args.ChangedButton == MouseButton.Left:
                self._finish_crop()
            args.Handled = True
            return
        self.viewer.on_up(args)

    @safe
    def vp_leave(self, sender, args):
        if self.viewer.drag is not None and not self.vp_host.IsMouseCaptured:
            self.viewer.drag = None

    @safe
    def vp_move(self, sender, args):
        if self._crop_drag is not None:
            if args.LeftButton == MouseButtonState.Pressed:
                self._move_face(args.GetPosition(self.vp_host))
            else:
                self._finish_crop()
            return
        self.viewer.on_move(args)

    @safe
    def vp_wheel(self, sender, args):
        if self._crop_drag is None:
            self.viewer.on_wheel(args)
        else:
            args.Handled = True

    @safe
    def tb_zoom_clash(self, sender, args):
        self.viewer.zoom_clash()

    @safe
    def tb_fit(self, sender, args):
        self.viewer.fit_all()

    @safe
    def tb_ghost(self, sender, args):
        on = self.viewer.toggle_ghost()
        self.btn_ghost.Opacity = 1.0 if on else 0.45

    # ---- ViewCube ------------------------------------------------------------------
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
            g.TriangleIndices = Int32Collection(Array[int]([0, 1, 2, 0, 2, 3]))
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
        self.cube_sync(self.viewer.az, self.viewer.el)

    def cube_sync(self, az, el):
        d, right, up = camera_vectors(az, el)
        k = 3.6
        self.cube_cam.Position = Point3D(d[0] * k, d[1] * k, d[2] * k)
        self.cube_cam.LookDirection = Vector3D(-d[0] * k, -d[1] * k, -d[2] * k)
        self.cube_cam.UpDirection = Vector3D(0.0, 0.0, 1.0)
        self._layout_navigation()
        # Compass letters follow the orbit but stay upright and clickable.
        for control, degrees in ((self.compass_n, 90.0), (self.compass_e, 0.0),
                                 (self.compass_s, -90.0), (self.compass_w, 180.0)):
            angle = math.radians(degrees) - az
            Canvas.SetLeft(control, 74.0 + math.sin(angle) * 65.0)
            Canvas.SetTop(control, 14.0 + math.cos(angle) * 16.0)

    def _layout_navigation(self):
        available_height = self.vp_host.ActualHeight or max(0.0, self.Height - 80.0)
        self.review_footer.MaxHeight = (min(440.0, max(260.0, available_height - 290.0))
                                       if self.review_editor.IsExpanded else 280.0)
        right_pad = (max(self.pnl_right.ActualWidth, 434.0) + 24.0
                     if self.pnl_right.Visibility == Visibility.Visible else 14.0)
        self.cube_host.Margin = Thickness(0, 48, right_pad, 0)
        left_pad = (max(self.pnl_left.ActualWidth, 314.0) + 24.0
                    if self.pnl_left.Visibility == Visibility.Visible else 18.0)
        if self.vp_host.ActualWidth > 0:
            self.clash_info_card.MaxWidth = max(130.0, self.vp_host.ActualWidth - left_pad - right_pad - 192.0)
        self.clash_info_card.Margin = Thickness(left_pad, 52, right_pad + 188.0, 0)

    @safe
    def navigation_layout_changed(self, sender, args):
        if hasattr(self, 'cube_cam'):
            self.cube_sync(self.viewer.az, self.viewer.el)

    @safe
    def cube_home_click(self, sender, args):
        self.viewer.preset(-50.0, 30.0)
        if self.viewer.clash_center is not None:
            self.viewer.zoom_clash()
        else:
            self.viewer.fit_all()

    @safe
    def cube_rotate_click(self, sender, args):
        self.viewer.az += math.radians(float(sender.Tag))
        self.viewer._apply_cam()

    @safe
    def cube_compass_click(self, sender, args):
        self.viewer.preset(float(sender.Tag), math.degrees(self.viewer.el))

    def _cube_view_from_point(self, point):
        values = [point.X, point.Y, point.Z]
        normal = [(1.0 if value >= 0 else -1.0) if abs(value) >= 0.38 else 0.0 for value in values]
        xy = math.hypot(normal[0], normal[1])
        if not any(normal):
            return None
        az = math.degrees(math.atan2(normal[1], normal[0])) if xy else math.degrees(self.viewer.az)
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

    @safe
    def cube_down(self, sender, args):
        if args.ChangedButton != MouseButton.Left:
            return
        p = args.GetPosition(self.cube_host)
        self.cube_drag = [p.X, p.Y, p.X, p.Y, False]
        self.cube_host.CaptureMouse()
        args.Handled = True

    @safe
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
            v = self.viewer
            v.az -= (p.X - st[2]) * 0.012
            v.el = max(-1.5, min(1.5, v.el + (p.Y - st[3]) * 0.012))
            v._apply_cam()
        st[2], st[3] = p.X, p.Y
        args.Handled = True

    @safe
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
                self.viewer.preset(view[0], view[1])
        args.Handled = True

    @safe
    def cube_leave(self, sender, args):
        if self.cube_drag is None:
            self._cube_hot(None)

    @safe
    def tab_left_click(self, sender, args):
        show = self.pnl_left.Visibility != Visibility.Visible
        self.pnl_left.Visibility = Visibility.Visible if show else Visibility.Collapsed
        self.tab_left.Opacity = 1.0 if show else 0.55
        self.overview.layout()
        self.cube_sync(self.viewer.az, self.viewer.el)

    @safe
    def tab_right_click(self, sender, args):
        show = self.pnl_right.Visibility != Visibility.Visible
        self.pnl_right.Visibility = Visibility.Visible if show else Visibility.Collapsed
        self.tab_right.Opacity = 1.0 if show else 0.55
        self.overview.layout()
        self.cube_sync(self.viewer.az, self.viewer.el)

    @safe
    def tb_isolate(self, sender, args):
        on = self.viewer.toggle_isolate()
        self.btn_isolate.Opacity = 1.0 if on else 0.45

    @safe
    def tb_iso(self, sender, args):
        self.viewer.preset(-50.0, 30.0)

    @safe
    def tb_top(self, sender, args):
        self.viewer.preset(-90.0, 85.0)

    @safe
    def tb_front(self, sender, args):
        self.viewer.preset(-90.0, 0.0)

    # ---- Revit selection / Revit 3D view -----------------------------------------------
    @safe
    def select_click(self, sender, args):
        sel = self._selected()
        if not sel:
            return
        ids = []
        for c in sel:
            for shown, eid in ((c.ShowA, c.ea), (c.ShowB, c.eb)):
                if shown and not any(eid_int(e) == eid_int(eid) for e in ids):
                    ids.append(eid)

        def act():
            if doc_ok():
                uidoc.Selection.SetElementIds(List[ElementId](ids))
        self.runner.post(once(act))

    @safe
    def show_click(self, sender, args):
        c = self.dg.SelectedItem
        if c is None:
            return
        margin = self._margin_ft()
        show_a, show_b = c.ShowA, c.ShowB
        if not (show_a or show_b):
            self.txt_summary.Text = u'Turn on Set A or Set B before going to Revit 3D.'
            return
        if show_a != show_b and eid_int(c.ea) == eid_int(c.eb):
            self.txt_summary.Text = (u'Both elements belong to the same Revit link. '
                                     u'Use this 3D preview to see one set independently; '
                                     u'turn both on to open that link in Revit 3D.')
            return
        self.runner.post(once(lambda: self._show_in_revit(c, margin, show_a, show_b)))

    def _get_or_create_view(self):
        for v in FilteredElementCollector(doc).OfClass(View3D):
            if not v.IsTemplate and ename(v) == VIEW_NAME:
                return v
        vft = None
        for t in FilteredElementCollector(doc).OfClass(ViewFamilyType):
            if t.ViewFamily == ViewFamily.ThreeDimensional:
                vft = t
                break
        v = View3D.CreateIsometric(doc, vft.Id)
        v.Name = VIEW_NAME
        return v

    def _show_in_revit(self, c, margin, show_a=True, show_b=True):
        if not doc_ok():
            return
        a = doc.GetElement(c.ea)
        b = doc.GetElement(c.eb)
        if a is None or b is None:
            forms.alert('One of the elements no longer exists. Re-run the clash test.',
                        title='Clash Detective')
            return
        visible_ids = []
        for shown, element in ((show_a, a), (show_b, b)):
            if shown and not any(eid_int(e) == eid_int(element.Id) for e in visible_ids):
                visible_ids.append(element.Id)
        if not visible_ids:
            return
        solid_id = solid_fill_id()
        t = Transaction(doc, 'Clash Detective - show clash')
        t.Start()
        try:
            view = self._get_or_create_view()
            blank = OverrideGraphicSettings()
            for eid in self.last_override_ids:
                try:
                    view.SetElementOverrides(eid, blank)
                except Exception:
                    pass
            if view.IsInTemporaryViewMode(TemporaryViewMode.TemporaryHideIsolate):
                view.DisableTemporaryViewMode(TemporaryViewMode.TemporaryHideIsolate)

            view.DetailLevel = ViewDetailLevel.Fine
            try:
                view.DisplayStyle = DisplayStyle.Shading
            except Exception:
                pass
            self.last_override_ids = []
            if show_a and not c.linkA:
                view.SetElementOverrides(a.Id, make_override(COLOR_A, solid_id))
                self.last_override_ids.append(a.Id)
            if show_b and not c.linkB:
                view.SetElementOverrides(b.Id, make_override(COLOR_B, solid_id))
                self.last_override_ids.append(b.Id)

            box = BoundingBoxXYZ()
            box.Min = XYZ(c.mn[0] - margin, c.mn[1] - margin, c.mn[2] - margin)
            box.Max = XYZ(c.mx[0] + margin, c.mx[1] + margin, c.mx[2] + margin)
            view.SetSectionBox(box)
            view.IsSectionBoxActive = True
            view.IsolateElementsTemporary(List[ElementId](visible_ids))
            t.Commit()
        except Exception:
            t.RollBack()
            raise
        uidoc.ActiveView = view
        uidoc.Selection.SetElementIds(List[ElementId](visible_ids))
        self._to_back()

    # ---- send window to the back / bring it back ---------------------------------
    def _mini_closing(self, sender, args):
        try:
            if getattr(self, '_shutting', False):
                return
            args.Cancel = True
            self._restore()
        except Exception:
            pass

    def _mini_click(self, sender, args):
        try:
            self._restore()
        except Exception as ex:
            logger.error('Clash Detective restore failed: {0}'.format(ex))

    def _to_back(self):
        if self._mini is None:
            m = Window()
            m.Title = u'Clash Detective'
            m.WindowStyle = WindowStyle.ToolWindow
            m.ResizeMode = ResizeMode.NoResize
            m.SizeToContent = SizeToContent.WidthAndHeight
            m.ShowInTaskbar = False
            m.WindowStartupLocation = WindowStartupLocation.Manual
            btn = Button()
            btn.Content = u'\u25c0  Back to Clash Detective'
            btn.Padding = Thickness(16, 8, 16, 8)
            btn.Margin = Thickness(6)
            btn.FontSize = 13
            btn.Click += self._mini_click
            m.Content = btn
            m.Closing += self._mini_closing
            try:
                WindowInteropHelper(m).Owner = Process.GetCurrentProcess().MainWindowHandle
            except Exception:
                m.Topmost = True
            self._mini = m
        m = self._mini
        m.Left = max(SystemParameters.WorkArea.Width - 340.0, 0.0)
        m.Top = 90.0
        self.Hide()                 # position / size / state are kept by Hide()
        m.Show()

    def _restore(self):
        if self._mini is not None:
            self._mini.Hide()
        self.Show()
        self.Activate()

    # ---- export ----------------------------------------------------------------------
    def _export_rows(self):
        if self._store_review_edits():
            self._save_state()
        return list(self.visible_clashes)

    @safe
    def export_csv_click(self, sender, args):
        rows = self._export_rows()
        if not rows:
            forms.alert('Nothing in the current filtered review list to export.', title='Clash Detective')
            return
        path = coord.output(self.coordination,'Clash Detective','csv')
        if path:
            write_text(path, review_utils.report_csv(rows))
            self.txt_summary.Text = u'Exported {0} visible clashes with owner and comments to {1}'.format(len(rows), path)

    @safe
    def export_html_click(self, sender, args):
        if self._html_export_running:
            return
        self._update_html_options()
        self.html_export_menu.IsOpen = not self.html_export_menu.IsOpen

    def _update_html_options(self):
        counts = [len(list(self.dg.SelectedItems)),len(self.visible_clashes),len(self.clashes)]
        labels = [u'Selected clashes',u'Current filtered list',u'All test clashes']
        for index in range(3):
            self.cb_html_scope.Items[index].Content = u'{0} ({1})'.format(labels[index],counts[index])
        index = max(0,min(2,self.cb_html_scope.SelectedIndex))
        count = counts[index]
        self.txt_html_count.Text = u'{0} clash(es) to export'.format(count)
        self.chk_html_saved.IsEnabled = bool(self.chk_html_snapshots.IsChecked)
        self.btn_export_html.IsEnabled = count>0 and not self._html_export_running and self.btn_run.IsEnabled

    @safe
    def html_options_changed(self, sender, args):
        if self._ready:
            self._update_html_options()

    @safe
    def export_html_run_click(self, sender, args):
        if self._html_export_running:
            return
        if not self.btn_run.IsEnabled:
            forms.alert('Wait for the clash test to finish before exporting HTML.', title='Clash Detective')
            return
        filtered = self._export_rows()
        selected = list(self.dg.SelectedItems)
        if not self.clashes:
            forms.alert('Run a clash test before exporting HTML.', title='Clash Detective')
            return
        options = {'scope':('selected','filtered','all')[max(0,min(2,self.cb_html_scope.SelectedIndex))],
                   'snapshots':bool(self.chk_html_snapshots.IsChecked),
                   'saved':bool(self.chk_html_saved.IsChecked)}
        rows = review_utils.export_rows(options['scope'],selected,filtered,self.clashes)
        if not rows:
            forms.alert('There are no clashes in that export scope.',title='Clash Detective')
            return
        self.html_export_menu.IsOpen = False
        path = coord.output(self.coordination,'Clash Detective','html')
        if path:
            self._html_export_running = True
            self._html_export_cancel = False
            self.btn_html.IsEnabled = False
            self.btn_cancel_html.Visibility = Visibility.Visible
            self.runner.post(self._job_export_html(path,rows,options,self._margin_ft()))

    @safe
    def cancel_html_click(self, sender, args):
        self._html_export_cancel = True
        self.txt_summary.Text = u'Cancelling HTML export...'

    def _html_pair_mesh(self,c,margin):
        raw = self.model_cache.get(c.Key)
        if raw is None:
            ea,eb = fetch_entry(c.refA),fetch_entry(c.refB)
            if ea is None or eb is None:
                raise ValueError('An element no longer exists. Re-run the clash test.')
            va,ia,vb,ib = [],[],[],[]
            for ent,vx,ix in ((ea,va,ia),(eb,vb,ib)):
                sols = get_solids(ent,_OPTS_FINE)
                try:
                    for solid,lo,hi,own in sols:
                        tri_solid(solid,0.35,vx,ix,PAIR_MAX_TRI)
                finally:
                    release(sols)
            raw = (va,ia,vb,ib)
        lo,hi = crop_bounds(c,margin)
        va,ia = clip_mesh(raw[0],raw[1],lo,hi)
        vb,ib = clip_mesh(raw[2],raw[3],lo,hi)
        if (not ia or not ib) and not c.Crop:
            return raw
        return va,ia,vb,ib

    def _job_export_html(self,path,rows,options,margin):
        from System.IO import StreamWriter
        temporary = path + '.' + uuid.uuid4().hex + '.tmp'
        stream = None
        missing = 0
        try:
            stream = StreamWriter(temporary,False,UTF8Encoding(True))
            scope = {'selected':u'Selected clashes','filtered':u'Current filtered list','all':u'All test clashes'}[options['scope']]
            stream.Write(review_utils.html_start(doc.Title,len(rows),scope,options['snapshots']))
            for index,c in enumerate(rows):
                yield
                if self._html_export_cancel or not doc_ok() or revit.doc != doc:
                    self.txt_summary.Text = u'HTML export cancelled. No report was replaced.'
                    return
                image,error = None,None
                if options['snapshots']:
                    try:
                        raw = self._html_pair_mesh(c,margin)
                        view = (c.SessionView or c.Viewpoint) if options['saved'] else None
                        image = html_snapshot.render_pair(raw,view)
                    except Exception as ex:
                        missing += 1
                        error = unicode(ex)
                stream.Write(review_utils.html_clash(c,image,error,options['snapshots']))
                self.txt_summary.Text = u'HTML export: {0}/{1} clashes. Cancel export to stop.'.format(index+1,len(rows))
            yield
            if self._html_export_cancel or not doc_ok() or revit.doc != doc:
                self.txt_summary.Text = u'HTML export cancelled. No report was replaced.'
                return
            stream.Write(review_utils.html_end())
            stream.Dispose()
            stream = None
            File.Move(temporary,path)
            self.txt_summary.Text = u'Exported {0} clashes to {1}{2}'.format(len(rows),path,
                u' | {0} snapshot(s) unavailable; see report.'.format(missing) if missing else u'')
        except Exception as ex:
            self.txt_summary.Text = u'HTML export failed; no report replaced: {0}'.format(ex)
            logger.error('HTML clash export failed: {0}'.format(ex))
        finally:
            if stream is not None:
                stream.Dispose()
            if File.Exists(temporary):
                File.Delete(temporary)
            self._html_export_running = False
            self.btn_html.IsEnabled = True
            self.btn_cancel_html.Visibility = Visibility.Collapsed


# --------------------------------------------------------------------------
# entry point
# --------------------------------------------------------------------------
if doc.IsFamilyDocument:
    forms.alert('Open a project, not a family.', exitscript=True)

# only one window at a time (the engine is persistent, so a re-run finds the old one)
_old = getattr(sys, '_clash_detective_win', None)
if _old is not None:
    try:
        _old.Close()
    except Exception:
        pass
    sys._clash_detective_win = None

categories = scan_categories()
try:
    _asm = int(BuiltInCategory.OST_Assemblies)
    if not any(int(eid_int(c[1])) == _asm for c in categories):
        _n = FilteredElementCollector(doc).OfClass(AssemblyInstance).GetElementCount()
        if _n:
            categories.append((u'Assemblies', ElementId(BuiltInCategory.OST_Assemblies), _n))
            categories.sort(key=lambda t: t[0].lower())
except Exception:
    pass
link_families = scan_link_families()
link_list = scan_links()
if not categories:
    forms.alert('No model categories with elements were found.', exitscript=True)

xaml = os.path.join(os.path.dirname(__file__), 'ui.xaml')
window = ClashWindow(xaml, categories, link_families, link_list)
sys._clash_detective_win = window
window.show(modal=False)
