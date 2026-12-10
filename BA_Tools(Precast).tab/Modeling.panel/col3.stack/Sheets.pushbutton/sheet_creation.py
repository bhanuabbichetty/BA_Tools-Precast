# -*- coding: utf-8 -*-
"""Strict Excel sheet creation; never renumber or overwrite an existing sheet."""
from pyrevit import DB
from pyrevit.revit.db.create import create_sheet
from pyrevit.revit.db.query import get_name
import excel_sheets


def existing_sheet_names(doc):
    return {s.SheetNumber.upper(): get_name(s)
            for s in DB.FilteredElementCollector(doc).OfClass(DB.ViewSheet)}


def preflight(doc, records):
    return excel_sheets.validate_records(records, existing_sheet_names(doc))


def create_excel_sheets(doc, title_block_id, records):
    symbol = doc.GetElement(title_block_id)
    if (symbol is None or symbol.Category is None or
            symbol.Category.Id != DB.ElementId(DB.BuiltInCategory.OST_TitleBlocks)):
        raise ValueError('Select a loaded title block type before creating sheets.')
    plan = preflight(doc, records)
    if plan['errors']:
        first = plan['errors'][0]
        raise ValueError('No sheets created. Excel row {0}: {1}'.format(first['row'],first['status']))
    for row in plan['ready']:
        if not DB.NamingUtils.IsValidName(row['number']) or not DB.NamingUtils.IsValidName(row['name']):
            raise ValueError('No sheets created. Excel row {0}: Revit does not accept this sheet number or name.'.format(row['row']))
    if not plan['ready']:
        return []
    transaction = DB.Transaction(doc, 'Sheet Generator - Excel list')
    transaction.Start()
    created = []
    try:
        for row in plan['ready']:
            sheet = create_sheet(row['number'], row['name'], titleblock_id=title_block_id, doc=doc)
            if sheet.SheetNumber != row['number'] or get_name(sheet) != row['name']:
                raise ValueError('Revit changed a sheet identifier. The Excel batch was rolled back.')
            created.append(sheet)
        if transaction.Commit() != DB.TransactionStatus.Committed:
            raise ValueError('Revit could not commit the sheet list.')
    except Exception:
        if transaction.GetStatus() == DB.TransactionStatus.Started:
            transaction.RollBack()
        raise
    return created
