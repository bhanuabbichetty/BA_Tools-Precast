# Clash Detective (pyRevit)

## Install
1. Copy the `ClashTools.extension` folder into a folder pyRevit scans for extensions
   (pyRevit tab > Settings > Custom Extension Directories), or into `%APPDATA%\pyRevit\Extensions`.
2. pyRevit tab > Reload.
3. A new **Clash** tab > **Coordination** panel > **Clash Detective** button appears.

## Use
1. Pick a preset or tick categories for **Set A** and **Set B** (same category in both sets is fine).
2. Adjust the minimum overlap volume (default 10 cm3) and run.
3. Select a clash and press **Show in 3D** (or double-click): a view called
   "Clash Detective 3D" is created/reused, with the two elements isolated and coloured
   (A orange, B blue), and a section box around the overlap.
4. Mark clashes Resolved / Ignored. Status is remembered per model in
   `%APPDATA%\ClashDetective\<model title>.json` and re-applied on the next run.
5. Export CSV or HTML (respects the status filter).

## Notes
- Hard clashes only: exact solid intersection (BooleanOperationsUtils) after a bounding-box broad phase.
- Elements in the open model only (linked models are not tested yet).
- Written for the default pyRevit IronPython 2.7 engine, Revit 2019+.
