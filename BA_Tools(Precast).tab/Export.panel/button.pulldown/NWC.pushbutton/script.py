# -*- coding: utf-8 -*-
"""Export one or more Revit 3D views to Navisworks Cache."""
__title__ = "Export\nNWC"
__author__ = "Bhanu Prakash A"

import os
import re
import shutil
import tempfile

import clr
from pyrevit import DB, forms, revit, script

clr.AddReference("PresentationFramework")
clr.AddReference("System.Windows.Forms")

from System import Environment, IntPtr
from System.IO import File, Path
from System.Windows import SystemParameters, Visibility
from System.Windows.Controls import CheckBox
from System.Windows.Forms import DialogResult, FolderBrowserDialog, NativeWindow
from System.Windows.Interop import WindowInteropHelper


TITLE = "Export NWC"
INVALID_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
RESERVED_NAME = re.compile(u'^(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])$', re.I)


def safe_stem(value):
    name = unicode(value or "").strip()
    if name.lower().endswith(".nwc"):
        name = name[:-4]
    name = INVALID_NAME.sub("_", name).strip(" .")[:140].rstrip(" .")
    if RESERVED_NAME.match(name.split(".")[0].rstrip()):
        name = "_" + name
    return name


def available_name(stem, used, folder=None):
    number = 1
    while True:
        suffix = "" if number == 1 else " ({})".format(number)
        filename = stem + suffix + ".nwc"
        if filename.lower() not in used:
            if not folder or not os.path.lexists(os.path.join(folder, filename)):
                used.add(filename.lower())
                return filename
        number += 1


class NwcWindow(forms.WPFWindow):
    def __init__(self, doc, views):
        xaml_path = os.path.join(os.path.dirname(__file__), "NWCExporter.xaml")
        forms.WPFWindow.__init__(self, xaml_path, handle_esc=False)
        self.MaxHeight = SystemParameters.WorkArea.Height
        self.Height = min(self.Height, self.MaxHeight)
        self.TitleGrip.MouseLeftButtonDown += self.drag_title
        self.HeaderClose.Click += self.close_window
        self.AvailableCount.Text = str(len(views))
        self.doc = doc
        self.rows = []
        self.suspend_refresh = True
        self.project_name = safe_stem(doc.Title) or "Revit model"
        self.config = script.get_config()
        previous = getattr(self.config, "last_output_folder", None)
        documents = Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments)
        self.default_folder = os.path.join(documents, "Revit Exports", "NWC")
        self.Folder.Text = previous or self.default_folder
        self.CustomName.Text = self.project_name

        for view in views:
            check = CheckBox()
            check.Content = view.Name
            check.Style = self.FindResource("ViewRow")
            check.IsChecked = view.Id == doc.ActiveView.Id
            check.Checked += self.refresh
            check.Unchecked += self.refresh
            self.ViewItems.Children.Add(check)
            self.rows.append((view, check))

        self.Search.TextChanged += self.filter_views
        self.SelectShown.Click += self.select_shown
        self.ClearViews.Click += self.clear_views
        self.Browse.Click += self.browse
        self.Naming.SelectionChanged += self.refresh
        self.CustomName.TextChanged += self.refresh
        self.Folder.TextChanged += self.refresh
        self.ExportButton.Click += self.export
        self.suspend_refresh = False
        self.refresh()

    def drag_title(self, sender, args):
        self.DragMove()

    def close_window(self, sender, args):
        self.Close()

    def filter_views(self, sender, args):
        query = self.Search.Text.strip().lower()
        for view, check in self.rows:
            check.Visibility = Visibility.Visible if query in view.Name.lower() else Visibility.Collapsed
        self.refresh()

    def select_shown(self, sender, args):
        self.suspend_refresh = True
        for view, check in self.rows:
            if check.Visibility == Visibility.Visible:
                check.IsChecked = True
        self.suspend_refresh = False
        self.refresh()

    def clear_views(self, sender, args):
        self.suspend_refresh = True
        for view, check in self.rows:
            check.IsChecked = False
        self.suspend_refresh = False
        self.refresh()

    def browse(self, sender, args):
        dialog = FolderBrowserDialog()
        owner = NativeWindow()
        try:
            owner.AssignHandle(WindowInteropHelper(self).Handle)
            dialog.Description = "Choose a folder for the NWC files"
            if os.path.isdir(self.Folder.Text):
                dialog.SelectedPath = self.Folder.Text
            if dialog.ShowDialog(owner) == DialogResult.OK:
                self.Folder.Text = dialog.SelectedPath
        finally:
            if owner.Handle != IntPtr.Zero:
                owner.ReleaseHandle()
            dialog.Dispose()

    def build_plan(self, folder=None):
        views = [view for view, check in self.rows if check.IsChecked]
        mode = self.Naming.SelectedIndex
        prefix = safe_stem(self.CustomName.Text) if mode == 2 else self.project_name
        if mode == 2 and not prefix:
            return []
        plan = []
        used = set()
        for view in views:
            view_name = safe_stem(view.Name) or "3D View"
            if mode == 1:
                stem = view_name
            elif len(views) == 1:
                stem = prefix
            else:
                stem = safe_stem(prefix[:64] + " - " + view_name)
            plan.append((view, available_name(stem, used, folder)))
        return plan

    def refresh(self, sender=None, args=None):
        if self.suspend_refresh:
            return
        custom = self.Naming.SelectedIndex == 2
        self.CustomName.Visibility = Visibility.Visible if custom else Visibility.Collapsed
        shown = sum(check.Visibility == Visibility.Visible for view, check in self.rows)
        selected = sum(bool(check.IsChecked) for view, check in self.rows)
        self.SelectedCount.Text = str(selected)
        self.ViewCount.Text = "{} shown".format(shown)
        plan = self.build_plan()
        self.PreviewLabel.Text = 'FILES TO EXPORT'
        self.Preview.Text = "\n".join(filename for view, filename in plan)
        self.ExportButton.IsEnabled = bool(plan and self.Folder.Text.strip())
        if not selected:
            self.Status.Text = "Select at least one 3D view."
        elif not plan:
            self.Status.Text = "Enter a valid custom name."
        elif not self.Folder.Text.strip():
            self.Status.Text = "Choose a destination folder."
        else:
            self.Status.Text = "Ready to export {} file(s).".format(len(plan))

    def options(self, view):
        opts = DB.NavisworksExportOptions()
        opts.ExportScope = DB.NavisworksExportScope.View
        opts.ViewId = view.Id
        opts.Coordinates = (DB.NavisworksCoordinates.Shared
                            if self.Coordinates.SelectedIndex == 0
                            else DB.NavisworksCoordinates.Internal)
        opts.ExportLinks = bool(self.Links.IsChecked)
        opts.ExportRoomGeometry = bool(self.RoomGeometry.IsChecked)
        opts.ExportRoomAsAttribute = bool(self.RoomAttributes.IsChecked)
        opts.ConvertElementProperties = bool(self.Properties.IsChecked)
        opts.ExportUrls = bool(self.Urls.IsChecked)
        opts.ConvertLights = bool(self.Lights.IsChecked)
        opts.FacetingFactor = 1.0
        return opts

    def export_view(self, view, filename, staging, folder):
        opts = self.options(view)
        try:
            self.doc.Export(staging, filename, opts)
        finally:
            opts.Dispose()
        source = os.path.join(staging, filename)
        if not os.path.isfile(source) or not os.path.getsize(source):
            raise IOError("The exporter did not produce a nonempty NWC file.")
        File.Move(source, os.path.join(folder, filename))

    def export(self, sender, args):
        from Autodesk.Revit.Exceptions import OperationCanceledException

        try:
            entered = Environment.ExpandEnvironmentVariables(self.Folder.Text.strip())
            drive, tail = os.path.splitdrive(entered)
            if not drive or (not tail.startswith(("\\", "/")) and not drive.startswith("\\\\")):
                raise ValueError("Enter a full folder path or use Browse.")
            folder = Path.GetFullPath(entered)
            plan = self.build_plan(folder)
            if not plan:
                return
            if not os.path.isdir(folder):
                os.makedirs(folder)
            staging = tempfile.mkdtemp(prefix=".ba-nwc-", dir=folder)
        except Exception as error:
            self.Status.Text = "Could not prepare the export folder: {}".format(error)
            return

        self.ExportButton.IsEnabled = False
        self.Status.Text = "Exporting {} view(s)...".format(len(plan))
        self.UpdateLayout()
        completed, failed = 0, 0
        results = []
        cancelled = False
        try:
            for view, filename in plan:
                try:
                    self.export_view(view, filename, staging, folder)
                    completed += 1
                    results.append("Created: " + filename)
                except OperationCanceledException:
                    results.append("Cancelled: " + view.Name)
                    cancelled = True
                    break
                except Exception as error:
                    failed += 1
                    results.append("Failed: {} - {}".format(view.Name, error))
        finally:
            try:
                shutil.rmtree(staging)
            except OSError:
                results.append("Temporary export folder could not be removed: " + staging)
            self.ExportButton.IsEnabled = True

        if completed:
            try:
                self.config.last_output_folder = folder
                script.save_config()
            except Exception as error:
                results.append("Could not remember the destination: {}".format(error))
        self.Status.Text = "{} created, {} failed.{}".format(
            completed, failed, " Export cancelled." if cancelled else "")
        self.PreviewLabel.Text = 'EXPORT RESULTS'
        self.Preview.Text = "\n".join([folder, ""] + results)


def main():
    doc = revit.doc
    if doc is None or doc.IsFamilyDocument:
        forms.alert("Open a Revit project before exporting.", title=TITLE)
        return
    if not DB.OptionalFunctionalityUtils.IsNavisworksExporterAvailable():
        forms.alert("The Navisworks NWC Export Utility for this Revit version is not available.",
                    title=TITLE)
        return
    views = sorted((view for view in DB.FilteredElementCollector(doc).OfClass(DB.View3D)
                    if not view.IsTemplate), key=lambda view: view.Name.lower())
    if not views:
        forms.alert("The project has no 3D views to export.", title=TITLE)
        return
    NwcWindow(doc, views).ShowDialog()


if __name__ == "__main__":
    main()
