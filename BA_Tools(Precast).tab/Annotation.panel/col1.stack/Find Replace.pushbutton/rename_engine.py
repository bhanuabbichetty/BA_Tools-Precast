import re
import uuid
from pyrevit import DB
from pyrevit.revit.db.query import get_name
from pyrevit.revit.db.update import set_name


def inventory(doc):
    records = []
    categories = {}
    for assembly in DB.FilteredElementCollector(doc).OfClass(DB.AssemblyInstance):
        categories[assembly.GetTypeId().Value] = assembly.NamingCategoryId.Value
    for element in DB.FilteredElementCollector(doc).OfClass(DB.AssemblyType):
        records.append({'id':element.Id.Value, 'group':'assembly:{}'.format(categories.get(element.Id.Value, 0)),
                        'kind':'Assembly', 'old':get_name(element), 'template':False})
    ignored = (DB.ViewType.ProjectBrowser, DB.ViewType.SystemBrowser, DB.ViewType.Internal, DB.ViewType.Undefined)
    for element in DB.FilteredElementCollector(doc).OfClass(DB.View):
        if isinstance(element, DB.ViewSheet) or element.ViewType in ignored:
            continue
        records.append({'id':element.Id.Value, 'group':'view',
                        'kind':'View template' if element.IsTemplate else 'View',
                        'old':get_name(element), 'template':element.IsTemplate})
    return records


def build_plan(doc, terms, replacement, assemblies=True, views=True, templates=False, match_case=False):
    terms = list(set(t for t in terms if t))
    if not terms:
        raise ValueError('Enter at least one search term. Use one term per line.')
    if not assemblies and not views:
        raise ValueError('Select assembly names, view names, or both.')
    pattern = re.compile('|'.join(re.escape(t) for t in sorted(terms, key=len, reverse=True)),
                         0 if match_case else re.IGNORECASE)
    all_records = inventory(doc)
    rows = []
    for record in all_records:
        if record['kind'] == 'Assembly' and not assemblies:
            continue
        if record['kind'] != 'Assembly' and (not views or (record['template'] and not templates)):
            continue
        new = pattern.sub(lambda match: replacement, record['old'])
        if new == record['old']:
            continue
        row = dict(record)
        row.update({'new':new, 'use':True, 'status':'Ready'})
        rows.append(row)
    rows.sort(key=lambda r:(r['kind'],r['old'].lower(),r['id']))
    validate(rows, all_records)
    return rows


def validate(rows, all_records):
    selected = dict((row['id'],row) for row in rows if row['use'])
    names = {}
    for record in all_records:
        row = selected.get(record['id'])
        name = row['new'] if row else record['old']
        key = (record['group'],name.upper())
        names.setdefault(key,[]).append(record['id'])
    for row in rows:
        if not row['use']:
            row['status'] = 'Excluded'
        elif not row['new'].strip() or not DB.NamingUtils.IsValidName(row['new']):
            row['status'] = 'Invalid or empty name'
        elif len(names.get((row['group'],row['new'].upper()),[])) > 1:
            row['status'] = 'Name conflict - correct or exclude'
        else:
            row['status'] = 'Ready'
    return rows


def apply(doc, rows):
    if doc.IsReadOnly:
        raise ValueError('The active project is read-only.')
    selected = [dict(row) for row in rows if row['use']]
    if not selected:
        raise ValueError('Select at least one row to replace.')
    current = inventory(doc)
    by_id = dict((record['id'],record) for record in current)
    for row in selected:
        record = by_id.get(row['id'])
        if not record or record['old'] != row['old'] or record['group'] != row['group']:
            raise ValueError('A name changed after the preview. Click Find / Preview again.')
    validate(selected,current)
    errors = [row for row in selected if row['status'] != 'Ready']
    if errors:
        raise ValueError('{}: {}'.format(errors[0]['old'],errors[0]['status']))
    tx = DB.Transaction(doc,'BA Tools - Find and Replace Names')
    tx.Start()
    try:
        for row in selected:
            element = doc.GetElement(DB.ElementId(row['id']))
            temporary = 'BA_Rename_' + uuid.uuid4().hex
            set_name(element,temporary)
        for row in selected:
            element = doc.GetElement(DB.ElementId(row['id']))
            set_name(element,row['new'])
            if get_name(element) != row['new']:
                raise ValueError('Revit did not accept the exact name for {}.'.format(row['old']))
        if tx.Commit() != DB.TransactionStatus.Committed:
            raise ValueError('Revit could not commit the name changes.')
    finally:
        if tx.GetStatus() == DB.TransactionStatus.Started:
            tx.RollBack()
    return len(selected)
