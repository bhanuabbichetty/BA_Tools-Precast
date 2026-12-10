import re
from System import Guid
from System.Drawing.Printing import PrinterSettings
from Autodesk.Revit.DB import (ColorDepthType, PageOrientationType, PaperPlacementType, PrintRange, PrintSetting,
    Transaction, TransactionGroup, TransactionStatus, ViewSet, ViewSheet, ViewSheetSet,
    VirtualPrinterType, ZoomType)

def validate_settings(settings):
    if not settings or not settings.printer:
        raise ValueError("Choose a printer in Print Settings.")
    driver = PrinterSettings()
    driver.PrinterName = settings.printer
    if not driver.IsValid:
        raise ValueError("The selected printer is unavailable. Choose it again in Print Settings.")
    if settings.copies < 1:
        raise ValueError("Enter at least one copy.")
    maximum = int(driver.MaximumCopies)
    if maximum > 0 and settings.copies > maximum:
        raise ValueError("The selected driver supports up to {} copies.".format(maximum))
    if not settings.fit_to_page and settings.zoom_percent < 1:
        raise ValueError("Enter a zoom percentage of at least 1.")
    if re.search(r"\b(pdf|xps|onenote|evernote|eps plotter|fax)\b",settings.printer,re.I):
        raise ValueError("Direct printing requires a printer queue. Use Export to PDF for a PDF file.")
    return driver

def selected_view_set(doc, sheets):
    views = ViewSet()
    ids = set()
    for sheet in sheets:
        if (not isinstance(sheet,ViewSheet) or not sheet.IsValidObject or sheet.Document != doc
                or sheet.IsPlaceholder or not sheet.CanBePrinted):
            raise ValueError("Every checked item must be a printable sheet in the active project.")
        key = sheet.Id.Value
        if key not in ids:
            views.Insert(sheet)
            ids.add(key)
    if not ids:
        raise ValueError("Check at least one printable sheet.")
    return views,ids

def snapshot(manager):
    original_range = manager.PrintRange
    settings = dict(printer=manager.PrinterName, range=original_range,
                    copies=manager.CopyNumber, print_to_file=manager.PrintToFile,
                    reverse=manager.PrintOrderReverse)
    if manager.IsVirtual != getattr(VirtualPrinterType,"None"):
        settings["combined"] = manager.CombinedFile
    if settings["print_to_file"]:
        settings["file_name"] = manager.PrintToFileName
    preset = manager.PrintSetup.CurrentPrintSetting
    settings["preset_id"] = preset.Id if isinstance(preset,PrintSetting) else None
    if original_range == PrintRange.Select:
        settings["collate"] = None
        try:
            settings["collate"] = manager.Collate
        except Exception:
            pass
    try:
        manager.PrintRange = PrintRange.Select
        sheet_setting = manager.ViewSheetSetting
        current = sheet_setting.CurrentViewSheetSet
        settings["sheet_set_id"] = current.Id if isinstance(current,ViewSheetSet) else None
        views = ViewSet()
        for view in sheet_setting.InSession.Views:
            views.Insert(view)
        settings["session_views"] = views
    finally:
        manager.PrintRange = original_range
    return settings

def restore(doc, manager, state):
    if manager.PrinterName != state["printer"]:
        manager.SelectNewPrintDriver(state["printer"])
    manager.PrintRange = PrintRange.Select
    trans = Transaction(doc,"Restore Revit print selection")
    if trans.Start() != TransactionStatus.Started:
        raise ValueError("Revit could not start restoring its print selection.")
    try:
        sheets = manager.ViewSheetSetting
        sheets.CurrentViewSheetSet = sheets.InSession
        sheets.CurrentViewSheetSet.Views = state["session_views"]
        if state["sheet_set_id"] is not None:
            sheets.CurrentViewSheetSet = doc.GetElement(state["sheet_set_id"])
        setup = manager.PrintSetup
        setup.CurrentPrintSetting = (doc.GetElement(state["preset_id"])
                                     if state["preset_id"] is not None else setup.InSession)
        if trans.Commit() != TransactionStatus.Committed:
            raise ValueError("Revit did not restore its print selection.")
    finally:
        if trans.GetStatus() == TransactionStatus.Started:
            trans.RollBack()
    manager.PrintRange = state["range"]
    manager.CopyNumber = state["copies"]
    manager.PrintOrderReverse = state["reverse"]
    manager.PrintToFile = state["print_to_file"]
    if state.get("file_name"):
        manager.PrintToFileName = state["file_name"]
    if "combined" in state:
        manager.CombinedFile = state["combined"]
    manager.Apply()
    if state.get("collate") is not None and manager.Collate != state["collate"]:
        manager.Collate = state["collate"]
        manager.Apply()

class DirectPrint(object):
    def __init__(self,doc,sheets,settings):
        self.driver = validate_settings(settings)
        if doc.IsReadOnly or doc.IsModifiable:
            raise ValueError("Print from an editable project with no active Revit transaction.")
        self.views,self.ids = selected_view_set(doc,sheets)
        self.doc,self.settings = doc,settings
        self.manager = doc.PrintManager
        self.state = snapshot(self.manager)
        self.target_state = None
        self.group = TransactionGroup(doc,"Temporary direct print setup")
        self.paper_name = ""
        self.dispatched = False

    def prepare(self):
        manager = self.manager
        settings = self.settings
        if settings.printer != manager.PrinterName:
            manager.SelectNewPrintDriver(settings.printer)
            if manager.PrinterName == settings.printer:
                self.target_state = snapshot(manager)
        if manager.PrinterName != settings.printer or manager.IsVirtual != getattr(VirtualPrinterType,"None"):
            raise ValueError("Revit did not select the requested physical printer queue.")
        manager.PrintRange = PrintRange.Select
        manager.PrintToFile = False
        manager.CopyNumber = settings.copies
        self.requested_paper = settings.paper_size
        if self.requested_paper == "Default":
            default_paper = self.driver.DefaultPageSettings.PaperSize
            self.requested_paper = default_paper.PaperName if default_paper else ""
        paper = next((p for p in manager.PaperSizes
                      if p.Name.strip().lower() == self.requested_paper.strip().lower()),None)
        if paper is None:
            raise ValueError("Revit does not offer paper size '{}' for '{}'. Choose an explicit paper size in Print Settings.".format(
                self.requested_paper or "Default",settings.printer))
        if self.group.Start() != TransactionStatus.Started:
            raise ValueError("Revit could not start the temporary print setup.")
        trans = Transaction(self.doc,"Prepare checked sheets for printing")
        if trans.Start() != TransactionStatus.Started:
            raise ValueError("Revit could not start preparing the checked sheets.")
        try:
            sheet_settings = manager.ViewSheetSetting
            sheet_settings.CurrentViewSheetSet = sheet_settings.InSession
            sheet_settings.CurrentViewSheetSet.Views = self.views
            setup = manager.PrintSetup
            if not setup.SaveAs("Temporary direct print " + Guid.NewGuid().ToString("N")):
                raise ValueError("Revit could not create a temporary print setting.")
            params = setup.CurrentPrintSetting.PrintParameters
            params.PaperSize = paper
            params.PageOrientation = (PageOrientationType.Landscape if settings.orientation == "Landscape"
                                      else PageOrientationType.Portrait)
            params.ZoomType = ZoomType.FitToPage if settings.fit_to_page else ZoomType.Zoom
            if not settings.fit_to_page:
                params.Zoom = settings.zoom_percent
            params.ColorDepth = (ColorDepthType.BlackLine if settings.color_mode == "Black and White"
                                 else ColorDepthType.Color)
            params.PaperPlacement = PaperPlacementType.Center
            params.HideCropBoundaries = settings.hide_crop_boundaries
            params.HideScopeBoxes = settings.hide_scope_boxes
            params.HideUnreferencedViewTags = settings.hide_unreferenced_tags
            if not setup.Save():
                raise ValueError("Revit could not save its temporary print parameters.")
            if trans.Commit() != TransactionStatus.Committed:
                raise ValueError("Revit could not prepare the checked sheets.")
        finally:
            if trans.GetStatus() == TransactionStatus.Started:
                trans.RollBack()
        self.verify()

    def verify(self):
        manager = self.manager
        settings = self.settings
        if (manager.PrinterName != settings.printer or manager.CopyNumber != settings.copies
                or manager.PrintRange != PrintRange.Select or manager.PrintToFile):
            raise ValueError("Revit did not keep the chosen printer, copy count, or print range.")
        ids = set(v.Id.Value for v in manager.ViewSheetSetting.CurrentViewSheetSet.Views)
        if ids != self.ids:
            raise ValueError("Revit's print range does not match the checked sheets.")
        params = manager.PrintSetup.CurrentPrintSetting.PrintParameters
        self.paper_name = params.PaperSize.Name if params.PaperSize else ""
        if not self.paper_name or self.paper_name.strip().lower() != self.requested_paper.strip().lower():
            raise ValueError("Revit did not retain the requested paper size.")
        orientation = PageOrientationType.Landscape if settings.orientation == "Landscape" else PageOrientationType.Portrait
        color = ColorDepthType.BlackLine if settings.color_mode == "Black and White" else ColorDepthType.Color
        zoom = ZoomType.FitToPage if settings.fit_to_page else ZoomType.Zoom
        if (params.PageOrientation != orientation or params.ColorDepth != color or params.ZoomType != zoom
                or (zoom == ZoomType.Zoom and params.Zoom != settings.zoom_percent)
                or params.PaperPlacement != PaperPlacementType.Center
                or params.HideCropBoundaries != settings.hide_crop_boundaries
                or params.HideScopeBoxes != settings.hide_scope_boxes
                or params.HideUnreferencedViewTags != settings.hide_unreferenced_tags):
            raise ValueError("Revit did not retain all requested print settings.")

    def submit(self):
        if self.dispatched:
            raise ValueError("This job has already been submitted.")
        self.verify()
        self.dispatched = True
        return self.manager.SubmitPrint()

    def restore(self):
        try:
            if self.group.GetStatus() == TransactionStatus.Started:
                if self.group.RollBack() != TransactionStatus.RolledBack:
                    raise ValueError("Revit could not remove the temporary print setup.")
        finally:
            try:
                if self.dispatched and self.target_state is not None:
                    restore(self.doc,self.manager,self.target_state)
            finally:
                restore(self.doc,self.manager,self.state)
