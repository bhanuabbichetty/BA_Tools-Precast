# -*- coding: utf-8 -*-
"""Queue an idle-time check only for hosts with a saved local baseline."""
__persistentengine__ = True
import os
import imp
from pyrevit import EXEC_PARAMS, HOST_APP, forms, script
from pyrevit.api import UI

def on_open():
    args=EXEC_PARAMS.event_args
    if str(args.Status)!='Succeeded':return
    doc=args.Document
    if doc is None or doc.IsLinked or doc.IsFamilyDocument or not doc.PathName:return
    path=os.path.join(os.path.dirname(os.path.dirname(__file__)),'BA_Tools(Precast).tab',
                      'Clash Detective.panel','ModelChangeTracker.pushbutton')
    if not os.path.isdir(os.path.join(os.environ['LOCALAPPDATA'],'BA_Tools','OpeningTracker')):return
    monitor=imp.load_source('ba_precast_open_monitor',os.path.join(path,'ba_monitor.py'))
    api=imp.load_source('ba_precast_open_scan',os.path.join(path,'ba_openings.py'))
    ui=HOST_APP.uiapp or UI.UIApplication(doc.Application)
    return monitor.schedule(ui,doc,api,forms.toast)

try:
    _job=on_open()
except Exception:
    script.get_logger().exception('Model Change Tracker could not schedule the project-open check.')
