import imp
import os
import sys

import clr
from pyrevit import forms, revit, script

clr.AddReference("PresentationFramework")
clr.AddReference("System.Xaml")
from System.IO import File
from System.Windows.Interop import WindowInteropHelper
from System.Windows.Markup import XamlReader

TITLE = "Panel Insulation"
BUNDLE = os.path.dirname(__file__)
BA_ROOT = os.path.abspath(os.path.join(BUNDLE, "..", "..", ".."))

def load_engine():
    path = os.path.join(BUNDLE, "panel_insulation_engine.py")
    if not os.path.isfile(path):
        raise ValueError("The shared Panel Insulation engine is missing from this bundle.")
    # Drop any copy cached earlier in this Revit session so an updated engine is really reloaded.
    sys.modules.pop("ba_panel_insulation_engine", None)
    engine = imp.load_source("ba_panel_insulation_engine", path)
    required = ("SETTING_FIELDS", "DEFAULT_LINE_STYLE", "SplitSettings",
                "selected_walls", "validate_panel_depths", "run")
    missing = [n for n in required if not hasattr(engine, n)]
    if missing:
        raise ValueError(
            "The Grout Tube Split engine does not provide: {}\n\nFile loaded:\n{}\n\n"
            "Update that extension to the version that has the Panel Insulation settings, "
            "then reload pyRevit.".format(", ".join(missing), path))
    return engine

class SettingsDialog(object):
    def __init__(self, engine, doc, selection):
        self.engine = engine
        self.doc = doc
        self.selection = selection
        self.settings = None
        with File.OpenRead(os.path.join(BUNDLE, "PanelInsulation.xaml")) as source:
            self.window = XamlReader.Load(source)
        WindowInteropHelper(self.window).Owner = revit.uidoc.Application.MainWindowHandle
        self.field_controls = dict((key, self.control(key)) for key, _, _ in engine.SETTING_FIELDS)
        self.control("headerDragArea").MouseLeftButtonDown += self.drag
        self.control("btnClose").Click += self.close
        self.control("run_button").Click += self.accept
        self.control("reset_button").Click += self.reset
        self.reset(None, None)
        self.control("selection_count").Text = "{} selected".format(len(selection))
        self.control("selection_text").Text = (
            "{} element(s) selected. New dimensions apply when creating a fresh split."
            .format(len(selection)) if selection
            else "Select a precast panel or its assembly in Revit before creating Parts.")
        self.control("run_button").IsEnabled = bool(selection)

    def drag(self, sender, event):
        self.window.DragMove()

    def close(self, sender, event):
        self.window.Close()

    def control(self, name):
        return self.window.FindName(name)

    def reset(self, sender, event):
        for key, _, value in self.engine.SETTING_FIELDS:
            self.field_controls[key].Text = str(value)
        self.control("line_style").Text = self.engine.DEFAULT_LINE_STYLE
        self.control("use_model_lines").IsChecked = True
        self.control("error_text").Text = ""
        self.control("status_text").Text = u"Ready \u2014 click CREATE PARTS"

    def accept(self, sender, event):
        try:
            style = ""
            if self.control("use_model_lines").IsChecked:
                style = self.control("line_style").Text.strip()
                if not style:
                    raise ValueError("Enter the Model Line style or turn off model-line boundaries.")
            values = dict((key, box.Text) for key, box in self.field_controls.items())
            settings = self.engine.SplitSettings(values, style)
            walls = self.engine.selected_walls(self.doc, self.selection, settings.line_style)
            self.engine.validate_panel_depths(self.doc, walls, settings)
            self.settings = settings
        except Exception as exc:
            self.control("error_text").Text = str(exc)
            self.control("status_text").Text = ""
            return
        self.window.DialogResult = True

def run():
    engine = load_engine()
    dialog = SettingsDialog(engine, revit.doc, list(revit.get_selection()))
    if dialog.window.ShowDialog():
        engine.run(dialog.settings, confirm=False, selection=dialog.selection)

if __name__ == "__main__":
    try:
        run()
    except Exception as exc:
        script.get_logger().debug("Panel Insulation failed", exc_info=True)
        forms.alert(str(exc), title=TITLE)
