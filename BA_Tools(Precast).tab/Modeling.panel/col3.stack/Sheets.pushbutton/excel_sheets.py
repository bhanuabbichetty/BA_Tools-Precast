# -*- coding: utf-8 -*-
"""Read a saved .xlsx sheet register without launching Excel or running formulas."""
import os
import re
import posixpath
import zipfile
import unicodedata
from decimal import Decimal, InvalidOperation
import xml.etree.ElementTree as ET

try:
    text_type = unicode
except NameError:
    text_type = str

MAX_SHEETS = 1000
NS = {'s': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
REL_NS = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
NUMBER_HEADERS = ('sheetnumber', 'sheetno', 'sno', 'drawingnumber')
NAME_HEADERS = ('sheetname', 'sheettitle', 'sname', 'drawingname', 'drawingtitle')
FORBIDDEN = '\\:{}[]|;<>?`~'


def _xml(archive, path):
    info = archive.getinfo(path)
    if info.file_size > 32 * 1024 * 1024:
        raise ValueError('This worksheet is too large. Copy the sheet list into the clean template.')
    return ET.fromstring(archive.read(path))


def _open(path):
    if not path.lower().endswith('.xlsx'):
        raise ValueError('Use an Excel Workbook (.xlsx). Save old .xls files as .xlsx first.')
    if os.path.getsize(path) > 50 * 1024 * 1024:
        raise ValueError('The workbook is too large. Use a separate workbook containing only the sheet list.')
    archive = zipfile.ZipFile(path, 'r')
    if len(archive.infolist()) > 3000 or sum(i.file_size for i in archive.infolist()) > 100 * 1024 * 1024:
        archive.close()
        raise ValueError('The workbook is too large for a sheet register. Use the clean template.')
    return archive


def _sheets(archive):
    book = _xml(archive, 'xl/workbook.xml')
    relationships = _xml(archive, 'xl/_rels/workbook.xml.rels')
    paths = {}
    for rel in relationships:
        if rel.get('TargetMode') == 'External':
            continue
        target = rel.get('Target', '')
        target = posixpath.normpath(target.lstrip('/') if target.startswith('/') else posixpath.join('xl', target))
        if target.startswith('xl/worksheets/'):
            paths[rel.get('Id')] = target
    return [{'name': s.get('name'), 'path': paths[s.get('{'+REL_NS+'}id')]}
            for s in book.findall('s:sheets/s:sheet', NS)
            if s.get('state', 'visible') == 'visible' and s.get('{'+REL_NS+'}id') in paths]


def workbook_sheets(path):
    archive = _open(path)
    try:
        rows = _sheets(archive)
        if not rows:
            raise ValueError('No visible worksheets were found.')
        return [r['name'] for r in rows]
    finally:
        archive.close()


def _column(reference):
    letters = re.match(r'[A-Za-z]+', reference or '')
    if letters is None:
        raise ValueError('A worksheet cell has no valid cell address.')
    index = 0
    for char in letters.group(0).upper():
        index = index * 26 + ord(char) - ord('A') + 1
    return index - 1


def _all_text(element):
    return u''.join(t.text or u'' for t in element.findall('.//s:t', NS))


def _cell(cell, shared, formats):
    kind = cell.get('t', 'n')
    raw = cell.find('s:v', NS)
    value = raw.text if raw is not None and raw.text is not None else u''
    formula = cell.find('s:f', NS) is not None
    if kind == 's':
        value = shared[int(value)] if value else u''
    elif kind == 'inlineStr':
        value = _all_text(cell)
    style = int(cell.get('s', '0'))
    return {'value': value, 'kind': kind, 'formula': formula,
            'format': formats[style] if style < len(formats) else 'General'}


def _value(cell, is_number):
    cell = cell or {'value': u'', 'kind': 'str', 'formula': False, 'format': 'General'}
    if cell['formula']:
        return u'', 'Formula cells are not imported. Paste Special > Values in Excel first.', None
    value = text_type(cell['value'] or u'').strip()
    if not value:
        return u'', None, None
    if cell['kind'] in ('s', 'str', 'inlineStr'):
        return value, None, None
    if cell['kind'] != 'n' or not is_number:
        return u'', 'Use text for this cell, not an error, date, boolean or numeric sheet name.', None
    try:
        number = Decimal(value)
        if not number.is_finite() or number != number.to_integral_value():
            raise ValueError()
        integer = text_type(int(number))
        if len(integer.lstrip('-')) > 15:
            raise ValueError()
        fmt = cell['format'].strip()
        if re.match(r'^0+$', fmt):
            integer = integer.zfill(len(fmt))
        elif fmt not in ('General', '@'):
            return u'', 'Set Sheet Number to Text. Date and complex numeric formats are not supported.', None
        return integer, None, 'Numeric sheet number: verify the displayed number and leading zeros.'
    except (ValueError, InvalidOperation, OverflowError):
        return u'', 'Store Sheet Number as Text to preserve the complete identifier.', None


def read_sheet(path, sheet_name):
    archive = _open(path)
    try:
        sheet = next((s for s in _sheets(archive) if s['name'] == sheet_name), None)
        if sheet is None:
            raise ValueError('The selected worksheet is not available.')
        shared = []
        if 'xl/sharedStrings.xml' in archive.namelist():
            shared = [_all_text(si) for si in _xml(archive, 'xl/sharedStrings.xml').findall('s:si', NS)]
        formats = ['General']
        if 'xl/styles.xml' in archive.namelist():
            styles = _xml(archive, 'xl/styles.xml')
            custom = {int(f.get('numFmtId')): f.get('formatCode', '') for f in styles.findall('s:numFmts/s:numFmt', NS)}
            formats = [custom.get(int(x.get('numFmtId', '0')), {0:'General', 1:'0', 49:'@'}.get(int(x.get('numFmtId', '0')), 'Unsupported format'))
                       for x in styles.findall('s:cellXfs/s:xf', NS)] or ['General']
        root = _xml(archive, sheet['path'])
        rows = []
        for index, row in enumerate(root.findall('s:sheetData/s:row', NS), 1):
            cells = {_column(c.get('r')): _cell(c, shared, formats) for c in row.findall('s:c', NS)}
            rows.append((int(row.get('r', str(index))), cells, row.get('hidden') == '1'))
        header = None
        for row_number, cells, hidden in rows[:20]:
            numbered = [i for i,c in cells.items() if re.sub(r'[^a-z0-9]', '', text_type(c['value']).lower()) in NUMBER_HEADERS]
            named = [i for i,c in cells.items() if re.sub(r'[^a-z0-9]', '', text_type(c['value']).lower()) in NAME_HEADERS]
            if numbered and named:
                if len(numbered) != 1 or len(named) != 1:
                    raise ValueError('Use exactly one Sheet Number column and one Sheet Name column.')
                header = (row_number, numbered[0], named[0]); break
        if header is None:
            raise ValueError('Headers not found. Put Sheet Number and Sheet Name in the first row, as in the sample.')
        header_row, number_col, name_col = header
        records = []
        for row_number, cells, hidden in rows:
            if row_number <= header_row:
                continue
            n, ne, nw = _value(cells.get(number_col), True)
            title, te, tw = _value(cells.get(name_col), False)
            if not (n or title or ne or te):
                continue
            errors = [e for e in (ne,te) if e]
            if hidden:
                errors.append('This row is hidden. Unhide or remove it in Excel before importing.')
            records.append({'row': row_number, 'number': n, 'name': title, 'use': True,
                            'errors': errors, 'warnings': [v for v in (nw,tw) if v]})
            if len(records) > MAX_SHEETS:
                raise ValueError('Import up to {0} sheets at a time. Split the list into smaller workbooks.'.format(MAX_SHEETS))
        if not records:
            raise ValueError('No sheet rows were found below the headers.')
        last_row = records[-1]['row']
        for merge in root.findall('s:mergeCells/s:mergeCell', NS):
            a,b = (merge.get('ref','')+':'+merge.get('ref','')).split(':')[:2] if ':' not in merge.get('ref','') else merge.get('ref').split(':')
            c1,c2 = sorted((_column(a),_column(b)))
            r1,r2 = sorted((int(re.search(r'\d+',a).group(0)),int(re.search(r'\d+',b).group(0))))
            if r2 >= header_row and r1 <= last_row and any(c1 <= c <= c2 for c in (number_col,name_col)):
                raise ValueError('Unmerge cells in the sheet-list columns before importing.')
        return {'records': records, 'header_row': header_row, 'worksheet': sheet_name}
    finally:
        archive.close()


def invalid_text(value):
    return any(c in FORBIDDEN or unicodedata.category(c) in ('Cc','Cf') for c in value)


def validate_records(records, existing):
    """existing maps upper-case sheet numbers to existing sheet names."""
    selected = {}
    for row in records:
        if row.get('use',True) and row['number']:
            selected[row['number'].upper()] = selected.get(row['number'].upper(),0)+1
    ready, errors, skipped = [], [], []
    for original in records:
        row = dict(original)
        problems = list(row.get('errors',[]))
        if not row.get('use',True):
            row['status']='Excluded';skipped.append(row);continue
        if not row['number']: problems.append('Sheet Number is required.')
        if not row['name']: problems.append('Sheet Name is required.')
        if invalid_text(row['number']) or invalid_text(row['name']): problems.append('Remove invalid or invisible characters. Do not use '+FORBIDDEN)
        if selected.get(row['number'].upper(),0)>1: problems.append('Duplicate Sheet Number in the selected Excel rows.')
        if problems:
            row['status']='Error: '+' '.join(problems);errors.append(row)
        elif row['number'].upper() in existing:
            if existing[row['number'].upper()] == row['name']:
                row['status']='Already exists - skipped';skipped.append(row)
            else:
                row['status']='Conflict: number exists with a different name';errors.append(row)
        else:
            row['status']='Ready to create'+(' - '+ '; '.join(row.get('warnings',[])) if row.get('warnings') else '')
            ready.append(row)
    all_rows = {r['row']:r for r in ready+errors+skipped}
    return {'ready':ready,'errors':errors,'skipped':skipped,'rows':[all_rows[r['row']] for r in records]}
