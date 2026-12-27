"""Select host walls and create face-hosted NCP-STR-MEP Cutout_V1 openings from supported linked cut-out families."""
import os
import imp
from pyrevit import revit, DB, UI, forms, script
engine = imp.load_source("ba_precast_linked_void_engine",
                         os.path.join(os.path.dirname(__file__), "void_engine.py"))
SOURCE_FAMILIES, TARGET_FAMILY = engine.SOURCE_FAMILIES, engine.TARGET_FAMILY
plan, execute = engine.plan, engine.execute
from Autodesk.Revit.Exceptions import OperationCanceledException


class WallFilter(UI.Selection.ISelectionFilter):
    def AllowElement(self, element):
        return isinstance(element, (DB.Wall, DB.AssemblyInstance))
    def AllowReference(self, reference, point):
        return False


def choose(mapping, title):
    choice = forms.SelectFromList.show(sorted(mapping.keys()), title=title, multiselect=False, button_name='Select')
    if not choice:
        script.exit()
    return mapping[choice]


def report(title, rows, skipped, failed):
    output = script.get_output()
    output.print_md('## ' + title)
    if rows:
        output.print_table(table_data=[
            [r['link'],r['source'],r['wall'],r['action'],r['assembly'] if r['assembly'] > 0 else '-',r['length_mm'],r['height_mm'],r['depth_mm'],r['opening_face'],r['projection_mm'],r.get('edge_trim_mm',0)]
            for r in rows], columns=['Link','Linked source ID','Host wall ID','Action','Assembly ID','Length mm','Height mm','Depth mm','Opening Face','Face projection mm','Clipped at panel edge mm'])
    if skipped or failed:
        output.print_table(table_data=list(skipped)+list(failed), columns=['Linked source ID','Reason'])


def main():
    doc = revit.doc
    if doc.IsFamilyDocument or doc.IsReadOnly:
        forms.alert('Open an editable wall project.', exitscript=True)
    selection = [doc.GetElement(i) for i in revit.uidoc.Selection.GetElementIds()]
    selected_link_ids = set(e.Id.Value for e in selection if isinstance(e, DB.RevitLinkInstance))
    walls = engine.host_walls(doc, selection)
    if not walls:
        try:
            refs = revit.uidoc.Selection.PickObjects(UI.Selection.ObjectType.Element, WallFilter(), 'Select the host walls or panel assemblies, then click Finish')
            walls = engine.host_walls(doc, [doc.GetElement(r.ElementId) for r in refs])
        except OperationCanceledException:
            script.exit()
    if not walls:
        script.exit()
    unsupported = [w.Id.Value for w in walls if w.WallType.Kind != DB.WallKind.Basic]
    if unsupported:
        forms.alert('Select basic walls only. Unsupported wall IDs: '+', '.join(str(i) for i in unsupported), exitscript=True)
    links = {}
    for link in DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance):
        ld = link.GetLinkDocument()
        if not ld:
            continue
        if selected_link_ids:
            if link.Id.Value not in selected_link_ids:
                continue
        if any(e.Symbol.Family.Name in SOURCE_FAMILIES for e in DB.FilteredElementCollector(ld).OfClass(DB.FamilyInstance)):
            links['{} [instance {}]'.format(link.Name,link.Id.Value)] = link
    if not links:
        forms.alert('No supported wall cut-out family was found in the selected or loaded links. Supported families: '+', '.join(SOURCE_FAMILIES), exitscript=True)
    selected_links = [links[k] for k in sorted(links)]
    types = dict((s.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM).AsString(),s) for s in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol) if s.Family.Name == TARGET_FAMILY)
    if not types:
        forms.alert('Load '+TARGET_FAMILY+' with instance Length, Height and Width parameters.', exitscript=True)
    base = types.get('MEP Cutout')
    if base is None:
        base = choose(types,'Select NCP-STR-MEP Cutout_V1 type')
    if base.Family.FamilyPlacementType != DB.FamilyPlacementType.WorkPlaneBased:
        forms.alert('The target family must support face hosting.', exitscript=True)
    if any(list(base.GetParameters(name)) for name in ['Length','Height','Width']):
        forms.alert('Length, Height and Width must all be instance parameters in the loaded target family.', exitscript=True)
    ready, skipped = [], []
    for link in selected_links:
        link_ready, link_skipped = plan(doc,link,walls)
        ready.extend(link_ready)
        skipped.extend(link_skipped)
    tested, failures = execute(doc,base,ready,preview=True)
    report('Wall preview: {} successful, {} skipped, {} failed'.format(len(tested),len(skipped),len(failures)),tested,skipped,failures)
    if not tested:
        forms.alert('No new openings passed the selected-wall preview. No model changes were retained. See the report.', exitscript=True)
    good = set(r['key'] for r in tested)
    ready = [item for item in ready if item['key'] in good]
    existing_count = sum(1 for i in ready if 'existing' in i)
    message = ('Selected walls: {}\nNew wall cuts: {}\nExisting cutouts to add to assemblies: {}\nSkipped or failed: {}\n\n'
               'Shared openings use a cut per wall in the same assembly. New cutouts are added to the host assembly.\n'
               'Source links: {}\nLinked dimensions are used without clearance. Small overhangs at panel ends are clipped to the panel edge and reported.\n'
               'Openings are projected onto the intersected wall face; see the report for projection distances.\n'
               'NCP-STR-MEP Cutout_V1 | MF = erection mark side, BE = opposite, Full Opening = both off.\n'
               'Schedule Level follows the host wall. The preview was rolled back.\n\nApply these changes?').format(len(walls),len(ready)-existing_count,existing_count,len(skipped)+len(failures),
        ', '.join(link.GetLinkDocument().Title for link in selected_links))
    if not forms.alert(message,yes=True,no=True):
        script.exit()
    created, failures = execute(doc,base,ready,preview=False)
    added = sum(1 for r in created if r['action'] == 'Add existing')
    summary = 'Created {} cuts. Added {} existing cutouts to assemblies. {} failed.'.format(len(created)-added,added,len(failures))
    report(summary,created,[],failures)
    forms.alert(summary+' See the report.\nUndo with Ctrl+Z.')


try:
    main()
except OperationCanceledException:
    script.exit()
except Exception as error:
    forms.alert('Linked Wall Voids could not finish:\n'+str(error))
