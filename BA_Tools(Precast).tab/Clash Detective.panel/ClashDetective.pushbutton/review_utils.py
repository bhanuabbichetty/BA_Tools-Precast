# -*- coding: utf-8 -*-
"""Plain-data clash review functions. No Revit API or UI calls."""
import math

try:
    text_type = unicode
except NameError:
    text_type = str

STATUSES = [u'Active', u'Reviewed', u'Resolved', u'Ignored']


def valid_viewpoint(value):
    try:
        values = [value['az'], value['el'], value['distance']] + list(value['target'])
        return (len(value['target']) == 3 and value['distance'] > 0 and
                all(not math.isnan(float(v)) and not math.isinf(float(v)) for v in values))
    except (KeyError, TypeError, ValueError, OverflowError):
        return False


def normalise_record(value):
    """Read legacy status-only JSON and current review records."""
    if isinstance(value, dict):
        status = value.get('status', u'Active')
        owner = text_type(value.get('owner') or '')
        comment = text_type(value.get('comment') or '')
        camera = value.get('viewpoint')
    else:
        status, owner, comment, camera = value, u'', u'', None
    return {'status': status if status in STATUSES else u'Active',
            'owner': owner, 'comment': comment,
            'viewpoint': camera if valid_viewpoint(camera) else None}


def apply_record(clash, value):
    record = normalise_record(value)
    clash.Status = record['status']
    clash.Owner = record['owner']
    clash.Comment = record['comment']
    clash.Viewpoint = record['viewpoint']
    update_summary(clash)


def restore_detected_clash(clash, value):
    """A detected overlap cannot stay hidden behind its previous Resolved state."""
    apply_record(clash, value)
    reopened = clash.Status == u'Resolved'
    if reopened:
        clash.Status = u'Active'
    return reopened


def update_summary(clash):
    comment = u' '.join(clash.Comment.split())
    clash.ReviewText = u' | '.join(v for v in (clash.Owner, comment) if v)


def record_for(clash):
    return {'status': clash.Status, 'owner': clash.Owner,
            'comment': clash.Comment, 'viewpoint': clash.Viewpoint}


def has_review(record):
    return (record['status'] != u'Active' or bool(record['owner']) or
            bool(record['comment']) or record['viewpoint'] is not None)


def group_key(clash, mode):
    if mode == 1:
        return getattr(clash, 'PanelKey', u'{0}:{1}'.format(*clash.uidA))
    if mode == 2:
        return clash.Level or u'(No level)'
    if mode == 3:
        return clash.Title
    return u''


def group_label(clash, mode):
    if mode == 1:
        return getattr(clash, 'PanelLabel', u'{0} [Id {1}]'.format(clash.LabelA, clash.IdA))
    return group_key(clash, mode)


def base_rows(clashes, status=None, search=u''):
    words = (search or u'').lower().split()
    result = []
    for c in clashes:
        if status and c.Status != status:
            continue
        haystack = u' '.join(text_type(v) for v in
            (c.Id, c.LabelA, c.LabelB, c.IdA, c.IdB, c.Level,
             c.Title, c.Status, c.Owner, c.Comment, getattr(c, 'PanelLabel', u''))).lower()
        if all(word in haystack for word in words):
            result.append(c)
    return result


def groups_for(rows, mode):
    groups = {}
    if not mode:
        return []
    for c in rows:
        key = group_key(c, mode)
        if key not in groups:
            groups[key] = {'key': key, 'label': group_label(c, mode), 'count': 0}
        groups[key]['count'] += 1
    return sorted(groups.values(), key=lambda g: (-g['count'], g['label'].lower(), g['key']))


def visible_rows(rows, mode=0, selected_group=None, sort=0):
    result = [c for c in rows if selected_group is None or group_key(c, mode) == selected_group]
    if sort == 1:
        return sorted(result, key=lambda c: (c.Level, c.LabelA, c.IdA, -c.Volume, c.Key))
    if sort == 2:
        return sorted(result, key=lambda c: (STATUSES.index(c.Status), -c.Volume, c.Key))
    return sorted(result, key=lambda c: (-c.Volume, c.Key))


REPORT_HEAD = [u'ID', u'Clash', u'Review panel / Set A group', u'Element A', u'Id A', u'Element B', u'Id B',
               u'Level', u'Overlap cm3', u'Status', u'Owner', u'Comment',
               u'Saved viewpoint', u'X mm', u'Y mm', u'Z mm', u'Stable clash key']


def report_values(c):
    center = [u'{0:.1f}'.format((c.mn[i] + c.mx[i]) * 0.5 * 304.8) for i in range(3)]
    return [c.Id, c.Title, group_label(c, 1), c.LabelA, c.IdA, c.LabelB, c.IdB, c.Level, c.VolumeText,
            c.Status, c.Owner, c.Comment, u'Yes' if c.Viewpoint else u'No'] + center + [c.Key]


def report_csv(rows):
    def cell(value):
        return u'"' + text_type(value).replace(u'"', u'""') + u'"'
    return u'\r\n'.join(u','.join(cell(v) for v in row)
                        for row in [REPORT_HEAD] + [report_values(c) for c in rows])


def escape_html(value):
    return (text_type(value).replace(u'&', u'&amp;').replace(u'<', u'&lt;')
            .replace(u'>', u'&gt;').replace(u'"', u'&quot;'))


def export_rows(scope, selected, filtered, all_rows):
    if scope not in ('selected','filtered','all'):
        raise ValueError('Unknown HTML export scope.')
    return list({'selected':selected,'filtered':filtered,'all':all_rows}[scope])


def html_start(title, count, scope, snapshots):
    return (u'<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            u'<title>BA Tools - Clash review</title><style>'
            u'body{font-family:Segoe UI,Arial,sans-serif;margin:24px;background:#edf1f6;color:#182536}'
            u'main{max-width:1100px;margin:auto}header{background:#111b2c;color:white;padding:20px;border-radius:8px}'
            u'h1{font-size:22px;margin:0 0 8px}h2{font-size:16px;margin:0 0 14px}'
            u'article{background:white;padding:20px;margin:18px 0;border:1px solid #d1dbe7;border-radius:8px;break-inside:avoid}'
            u'.snapshot{margin:0 0 16px}.snapshot img{display:block;width:100%;max-width:800px;height:auto;margin:auto;border:1px solid #dae2ec}'
            u'.legend{font-size:12px;margin:8px 0}.a{color:#a65000;font-weight:bold}.b{color:#1767bb;font-weight:bold}'
            u'.warning{background:#fff4d6;padding:14px;border:1px solid #dec17a}'
            u'dl{display:grid;grid-template-columns:180px 1fr;margin:0;font-size:12px}dt,dd{padding:7px;border-top:1px solid #e1e6ee;white-space:pre-wrap;overflow-wrap:anywhere}'
            u'dt{font-weight:600;background:#f5f7fa}dd{margin:0}footer{font-size:12px;color:#53657c;margin:20px 0}'
            u'@media print{body{background:white;margin:0}header{color:black;background:white}article{border:1px solid #aaa}.snapshot img{max-height:300px;object-fit:contain}}'
            u'@media(max-width:600px){body{margin:8px}dl{grid-template-columns:110px 1fr}}'
            u'</style></head><body><main><header><h1>BA TOOLS | CLASH REVIEW</h1><div>' + escape_html(title) +
            u'</div><p>{0} clashes | {1} | {2}</p></header>'.format(count,escape_html(scope),
                u'Embedded snapshots' if snapshots else u'Text report'))


def html_clash(c, snapshot=None, error=None, include_snapshots=False):
    image = u''
    if include_snapshots:
        if snapshot:
            image = (u'<div class="snapshot"><img loading="lazy" alt="Isolated clash {0}: Set A orange and Set B blue" src="data:image/png;base64,{1}">'
                     u'<p class="legend"><span class="a">Set A - orange</span> | <span class="b">Set B - blue</span> | Local clash view; surrounding model hidden.</p></div>').format(escape_html(c.Id),snapshot)
        else:
            image = u'<p class="warning">Snapshot unavailable: {0}</p>'.format(escape_html(error or 'Geometry could not be rendered.'))
    details = u''.join(u'<dt>{0}</dt><dd>{1}</dd>'.format(escape_html(label),escape_html(value))
                       for label,value in zip(REPORT_HEAD,report_values(c)))
    return u'<article><h2>{0} | {1}</h2>{2}<dl>{3}</dl></article>'.format(escape_html(c.Id),escape_html(c.Title),image,details)


def html_end():
    return u'<footer>BA Tools - Clash Detective. Images are review illustrations; use the Revit model to verify dimensions and coordination.</footer></main></body></html>'


def report_html(rows, title, snapshots=None, scope=u'Filtered clashes'):
    return (html_start(title,len(rows),scope,snapshots is not None) +
            u''.join(html_clash(c,(snapshots or {}).get(c.Key),include_snapshots=snapshots is not None) for c in rows) + html_end())
