import os

import clr
from pyrevit.coreutils import logger, yaml

clr.AddReference("AdWindows")
clr.AddReference("WindowsBase")

from Autodesk.Windows import ComponentManager, RibbonSplitButton, RibbonToolTip
from System import Action
from System.Windows.Threading import Dispatcher, DispatcherPriority


def apply_export_tooltip():
    ribbon = ComponentManager.Ribbon
    if ribbon is None:
        return
    for tab in ribbon.Tabs:
        if tab.Title != "BA_Tools(Precast)":
            continue
        for panel in tab.Panels:
            if panel.Source is None or panel.Source.Title != "Export":
                continue
            for item in panel.Source.Items:
                if not isinstance(item, RibbonSplitButton) or item.Text != "Export":
                    continue
                tooltip = RibbonToolTip()
                tooltip.Title = "Export"
                tooltip.Content = export_tooltip
                item.ToolTip = tooltip
                item.ResolveToolTip()
                return


metadata = yaml.load_as_dict(os.path.join(
    os.path.dirname(__file__), "BA_Tools(Precast).tab", "Export.panel",
    "button.pulldown", "bundle.yaml"))
export_tooltip = "{}\n\nBundle Name:\nbutton (pulldown)\n\nAuthor(s):\n{}".format(
    metadata["tooltip"].rstrip(), metadata["author"])
def refresh_export_tooltip():
    try:
        apply_export_tooltip()
    except Exception as error:
        logger.get_logger(__name__).debug("Could not set Export tooltip: %s", error)


Dispatcher.CurrentDispatcher.BeginInvoke(
    DispatcherPriority.ContextIdle, Action(refresh_export_tooltip))
