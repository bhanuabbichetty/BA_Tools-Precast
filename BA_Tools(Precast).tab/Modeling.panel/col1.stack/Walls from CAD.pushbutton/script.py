"""Walls from CAD
Version = 1.0
Date    = 16.11.2026
__________________________________________________________________
Description:

Automatically creates Revit walls from linked
CAD wall outlines, one wall type per CAD layer.

- Reads the linked DWG directly through Revit.
- Detects wall layers and thickness from the
  layer name (e.g. NCP_Wall-250mm).
- Pairs the two wall faces and places the wall
  on the centreline of each run.
- Uses an existing wall type of the same width,
  or creates a missing one (optional).
- Per-layer top offset, saved between sessions.
- Fills keyway gaps and skips duplicates.
__________________________________________________________________
Placement Logic:

- Wall faces = parallel CAD lines one wall
  thickness apart on the same layer.
- ERECTION_MARK layer decides the exterior face.
- Wall is flipped and set to Finish Face:
  Exterior to match the marked face.
- Base: selected level, fixed +16 mm offset.
- Top: selected level + layer top offset.
- All walls are created in one undo step.
__________________________________________________________________
How-to:

-> Open a floor / structural / ceiling plan.
-> Optional: select the linked CAD file.
-> Click the pushbutton.
-> Choose CAD link, base level and top level.
-> Click READ CAD.
-> Tick layers and set each top offset (mm).
-> Review the preview, then click CREATE WALLS.
__________________________________________________________________
Notes:

- Straight, orthogonal wall outlines only.
- CAD dimension slash ticks are recognised.
- Actual curved or diagonal wall faces are unsupported.
- Every wall face needs an ERECTION_MARK line
  or triangle touching the exterior face.
- Overlapping existing walls are reported as
  conflicts and are not changed.
- CAD link must be loaded and planar.
__________________________________________________________________
last update:
- [16.11.2026] - 1.0 RELEASE


Bundle Name:
WallsFromCAD (pushbutton)
"""
from pyrevit import revit,DB,forms,script
from wall_setup import WallSetup
import cad_source


try:
    doc=revit.doc
    view=doc.ActiveView
    if doc.IsFamilyDocument or not isinstance(view,DB.ViewPlan) or view.IsTemplate:
        forms.alert('Open a floor, structural or ceiling plan in a project first.',exitscript=True)
    selected=set(cad_source.eid(element) for element in revit.get_selection())
    WallSetup(doc,view,selected,__revit__.MainWindowHandle).show()
except Exception as error:
    script.get_logger().exception('Walls from CAD failed')
    forms.alert('Walls from CAD could not open.\n\n'+unicode(error))
