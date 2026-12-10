# BA_Tools (Precast)

A pyRevit extension for precast modeling, documentation, and coordination in Autodesk Revit.

| Ribbon panel | Tools |
| --- | --- |
| Workset | Review and create project worksets |
| Annotation | Add elevation dimensions, find and replace names, and create grids from links |
| Parameter Value | Update Comments and Mark values |
| Modeling | Create walls from CAD, dowels, loops, erection marks, insulation Parts, hollow core, sheets, and wall voids |
| Assembly | Create and orient wall assemblies, then create assembly views |
| Export | Export or print sheets and batch export 3D views to Navisworks Cache |
| Clash Detective | Review host and linked-model clashes and export CSV or HTML reports |

## Install

1. Copy or clone this repository into a pyRevit extension directory and name the checkout folder `BA_Tools(Precast).extension`.
2. In Revit, select **pyRevit > Reload**.
3. Open the **BA_Tools(Precast)** tab. Individual commands have tooltips with setup and usage instructions.

Most scripts use pyRevit's IronPython engine. Check individual commands for Revit version requirements. Export NWC also requires the matching Navisworks NWC Export Utility.

Project-specific wall settings and saved viewport layouts are local to each checkout. The repository includes the Excel sheet list template.
