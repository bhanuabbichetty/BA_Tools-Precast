BA TOOLS - CREATE SHEETS FROM EXCEL

1. Open Create Sheets and select the title block for all new sheets.
2. Choose Excel sheet list under Input Option, then Load Excel (.xlsx).
3. Choose the Sheets worksheet and review each row's status.
4. Uncheck rows you do not want. Correct errors in Excel, save, then reload.
5. Click Generate Sheets. This creates sheets only; it does not place views.

WORKBOOK LAYOUT
Use the bundled BA_Sheet_List_Template.xlsx or Save sample Excel in the dialog.
The sample contains 42 precast drawings with a general heading on row 1.
Keep Sheet Number and Sheet Name as the two headers on row 3 (headers may be within the first 20 rows):
Sheet Number | Sheet Name
00412        | ELEVATION A & B
00413        | ELEVATION C & D

Format Sheet Number as Text BEFORE entering numbers to preserve leading zeros.
The sample already formats both columns as Text through row 1000.
Use one sheet per row. Blank rows are ignored. Maximum 1000 sheet records.
Use literal values, not formulas. Paste Special > Values for calculated lists.
Avoid merged cells and hidden data rows in the table. Use .xlsx, not .xls/.xlsm.
Sheet numbers must be unique. Sheet names may repeat.

PREVIEW AND CREATION
Numbers and names are preserved exactly; no automatic suffix is added in Excel mode.
An existing sheet with the same number and name is skipped.
An existing number with a different name is a conflict and blocks creation.
Missing/invalid values and duplicate selected numbers also block creation.
Unchecking a row excludes it from validation and creation.
Validation runs again immediately before creation. If creating any row fails,
the entire new Excel batch is rolled back. Existing sheets are not renamed.
The importer reads the workbook directly; it does not launch Microsoft Excel.
The original manual card option remains available.
