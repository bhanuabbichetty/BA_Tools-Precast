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

## GitHub updates and the pyRevit catalog

- `extension.json` describes the extension to pyRevit.
- `extensions.json` is a pyRevit catalog containing the GitHub repository URL.
  To register it, run `pyrevit extensions sources add "<full path to extensions.json>"`.
- The GitHub repository is private. Clone or fetch it in GitHub Desktop with an
  account that can access the repository. Use the local catalog from that clone.
- To use a GitHub Desktop checkout directly, point pyRevit at a folder or Windows
  directory junction named `BA_Tools(Precast).extension` whose root contains
  `extension.json` and `BA_Tools(Precast).tab`.
- Pull updates in GitHub Desktop, then select **pyRevit > Reload** in Revit.
  The JSON catalog lists the extension. GitHub Desktop transfers the code.
