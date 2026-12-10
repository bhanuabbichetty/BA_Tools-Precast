# -*- coding: utf-8 -*-
__title__ = "Sheet Generator"
__doc__ = """Version = 2.1  -  BA Tools
_____________________________________________________________________
Description:
Create new Sheets with Sheet Number, Sheet Name and a selected Title Block.
No views are placed - sheets only.
Optional Excel (.xlsx) import previews sheet numbers and names before creation.
_____________________________________________________________________
How-to:
-> Select a Title Block from the dropdown
-> Fill in Sheet Number and Sheet Name on each card
-> Click [+] to add more sheet cards
-> Click [GENERATE SHEETS] to create all sheets in the project
_____________________________________________________________________"""

# IMPORTS
from Autodesk.Revit.DB import *
from pyrevit import forms, script
import wpf, os, clr, shutil
import excel_sheets
import sheet_creation
from pyrevit.revit.db.query import get_name

clr.AddReference("System")
clr.AddReference("System.Data")
from System.Data import DataTable
from System.Windows import Window, Thickness, CornerRadius, Visibility
from System.Windows.Controls import (Orientation, DockPanel, Button, ComboBoxItem,
                                     TextBox, StackPanel, TextBlock, Border, Grid, DataGridEditingUnit)
from System.Windows import HorizontalAlignment, VerticalAlignment
from System.Windows.Input import MouseButtonState, Cursors
from System.Windows.Media import SolidColorBrush, ColorConverter
import System

# VARIABLES
PATH_SCRIPT = os.path.dirname(__file__)

# BA Tools palette (matches SheetGeneratorUI.xaml / SheetReportUI.xaml)
CLR_ACCENT      = "#1976D2"
CLR_ACCENT_LITE = "#59BAFF"
CLR_PEACH       = "#F2B77C"
CLR_BG_CARD     = "#0E0E1A"
CLR_BG_INPUT    = "#101018"
CLR_TEXT        = "#DCDCEC"
CLR_TEXT_MUTED  = "#A0A0C0"
CLR_BORDER      = "#252535"

uidoc = __revit__.ActiveUIDocument
doc   = __revit__.ActiveUIDocument.Document
output = script.get_output()


def brush(hex_color):
    return SolidColorBrush(ColorConverter.ConvertFromString(hex_color))


# FUNCTIONS
def rename_sheet(sheet, sheet_name, sheet_number):
    """Rename ViewSheet, auto-appending * to avoid number conflicts."""
    forbidden = r'\:{}[]|;<>?`~'
    sheet_name   = ''.join(c for c in sheet_name   if c not in forbidden).strip()
    sheet_number = ''.join(c for c in sheet_number if c not in forbidden).strip()

    sheet.Name = sheet_name if sheet_name else "Unnamed Sheet"
    for _ in range(50):
        try:
            sheet.SheetNumber = sheet_number
            break
        except Exception:
            sheet_number += '*'


class BorderSheetCardReader:
    """Reads sheet_number and sheet_name from a card Border element."""
    def __init__(self, border_element):
        if not isinstance(border_element, Border):
            raise TypeError("Expected a Border element.")
        self.border = border_element
        self._parse()

    def _content_stack(self):
        """Card root may be a StackPanel or a Grid wrapping the StackPanel."""
        root = self.border.Child
        if isinstance(root, StackPanel):
            return root
        if isinstance(root, Grid):
            for child in root.Children:
                if isinstance(child, StackPanel):
                    return child
        raise ValueError("Could not find sheet card content.")

    def _parse(self):
        """Find the DockPanel that holds the two TextBoxes (not the label row)."""
        main_stack = self._content_stack()
        boxes = None
        for child in main_stack.Children:
            if not isinstance(child, DockPanel):
                continue
            text_boxes = [c for c in child.Children if isinstance(c, TextBox)]
            if len(text_boxes) >= 2:
                boxes = text_boxes
                break
        if boxes is None:
            raise ValueError("Could not find sheet number/name fields on this card.")
        self.sheet_number = boxes[0].Text.strip()
        self.sheet_name   = boxes[1].Text.strip()


# MAIN FORM
class SheetGeneratorUI(Window):
    def __init__(self, show=True):
        self._ui_ready = False
        self._loading_excel = False
        self._refreshing_excel = False
        self._excel_path = None
        self._excel_rows = []
        self._excel_plan = {'ready':[], 'errors':[], 'skipped':[], 'rows':[]}
        self.creation_mode = 'manual'
        path_xaml = os.path.join(PATH_SCRIPT, 'SheetGeneratorUI.xaml')
        wpf.LoadComponent(self, path_xaml)

        self.confirmed        = False
        self.sheet_data       = []      # [(number, name), ...] collected on Generate
        self.title_block_type = None

        self._excel_table = DataTable('ExcelSheets')
        for name, kind in [('Use', System.Boolean), ('ExcelRow', System.Int32),
                           ('Number', System.String), ('Name', System.String), ('Status', System.String)]:
            self._excel_table.Columns.Add(name, kind)
        self.UI_excel_grid.ItemsSource = self._excel_table.DefaultView
        self._excel_table.RowChanged += self._excel_row_changed

        self._populate_title_blocks()
        self._ui_ready = True
        self.UIe_mode_changed(None, None)
        self._update_status()
        if show:
            self.ShowDialog()

    # setup helpers
    def _populate_title_blocks(self):
        self.UI_combo_title_blocks.Items.Clear()
        tb_types = (FilteredElementCollector(doc)
                    .OfCategory(BuiltInCategory.OST_TitleBlocks)
                    .WhereElementIsElementType()
                    .ToElements())

        items = []
        for tb in tb_types:
            label = '[{}]  {}'.format(tb.FamilyName, get_name(tb))
            items.append((label, tb))
        items.sort(key=lambda x: x[0].lower())

        last_item = None
        for label, tb in items:
            tb_text            = TextBlock()
            tb_text.Text       = label
            tb_text.Foreground = brush(CLR_TEXT)
            item               = ComboBoxItem()
            item.Content       = tb_text
            item.Tag           = tb
            self.UI_combo_title_blocks.Items.Add(item)
            last_item = item

        if last_item:
            last_item.IsSelected = True

    def _update_status(self):
        try:
            excel = self.input_mode == 'excel'
            n = len(self._excel_plan['ready']) if excel else len(self.sheet_cards)
            self.UI_txt_count.Text    = "{} sheet{}".format(n, "" if n == 1 else "s")
            self.UI_status_main.Text = ("{0} ready / {1} skipped or excluded / {2} errors".format(
                n,len(self._excel_plan['skipped']),len(self._excel_plan['errors'])) if excel else
                "{} sheet{} ready to create".format(n, "" if n == 1 else "s"))
            self.UI_btn_generate.IsEnabled = (n > 0 and self.selected_title_block is not None and
                                              not (excel and self._excel_plan['errors']))
            item = self.UI_combo_title_blocks.SelectedItem
            if item is not None:
                self.UI_status_info.Text = "Title block: {}".format(item.Content.Text)
            else:
                self.UI_status_info.Text = "Title block: none selected"
        except Exception:
            pass

    @property
    def input_mode(self):
        return 'excel' if self.UI_combo_source.SelectedIndex == 1 else 'manual'

    def UIe_mode_changed(self, sender, e):
        if not self._ui_ready:
            return
        excel = self.input_mode == 'excel'
        self.UI_manual_scroll.Visibility = Visibility.Collapsed if excel else Visibility.Visible
        self.UI_excel_panel.Visibility = Visibility.Visible if excel else Visibility.Collapsed
        self.UI_excel_source.Visibility = Visibility.Visible if excel else Visibility.Collapsed
        self.UI_sheet_instruction.Text = ('Review the selected Excel rows before creating sheets.' if excel else
                                          'Set a number and name for each sheet')
        self.UI_number_help.Text = ('Excel numbers are preserved exactly. Existing exact matches are skipped. '
                                   'Duplicates and conflicting names must be corrected or unchecked.' if excel else
                                   'If a sheet number already exists in the project, * is appended automatically. '
                                   'Cards without a number are skipped.')
        self._update_status()

    def UIe_save_excel_template(self, sender, e):
        path = forms.save_file(file_ext='xlsx', default_name='BA_Sheet_List_Template')
        if path:
            source = os.path.join(PATH_SCRIPT, 'BA_Sheet_List_Template.xlsx')
            try:
                if os.path.normcase(os.path.abspath(source)) != os.path.normcase(os.path.abspath(path)):
                    shutil.copyfile(source, path)
                self.UI_status_main.Text = 'Excel template saved. Fill the Sheets worksheet, then load the saved file.'
            except Exception as ex:
                forms.alert('Could not save the template.\n\n'+unicode(ex), title='Sheet Generator')

    def UIe_load_excel(self, sender, e):
        path = forms.pick_file(file_ext='xlsx', title='Load sheet numbers and names from Excel')
        if not path:
            return
        self.load_excel_file(path)

    def load_excel_file(self, path):
        self.UI_combo_source.SelectedIndex = 1
        self._loading_excel = True
        try:
            names = excel_sheets.workbook_sheets(path)
            self._excel_path = path
            self.UI_excel_worksheets.Items.Clear()
            for name in names:
                item = ComboBoxItem()
                item.Content = name
                item.Tag = name
                self.UI_excel_worksheets.Items.Add(item)
            chosen = next((i for i,n in enumerate(names) if n.lower() == 'sheets'), 0)
            self.UI_excel_worksheets.SelectedIndex = chosen
            self.UI_excel_file.Text = os.path.basename(path)
            self.UI_excel_file.ToolTip = path
        except Exception as ex:
            self._clear_excel('Could not read workbook: '+unicode(ex))
            return
        finally:
            self._loading_excel = False
        self.UIe_excel_worksheet_changed(None, None)

    def UIe_excel_worksheet_changed(self, sender, e):
        if not self._ui_ready or self._loading_excel or not self._excel_path:
            return
        item = self.UI_excel_worksheets.SelectedItem
        if item is None:
            return
        try:
            data = excel_sheets.read_sheet(self._excel_path, unicode(item.Tag))
            self._excel_rows = data['records']
            self._refreshing_excel = True
            self._excel_table.Rows.Clear()
            for row in self._excel_rows:
                self._excel_table.Rows.Add(True,row['row'],row['number'],row['name'],'Checking...')
            self.UI_excel_message.Text = '{0} rows loaded from {1}. Header row: {2}. Uncheck any rows to exclude.'.format(
                len(self._excel_rows),data['worksheet'],data['header_row'])
        except Exception as ex:
            self._clear_excel(unicode(ex))
            return
        finally:
            self._refreshing_excel = False
        self._refresh_excel_preview()

    def _clear_excel(self, message):
        self._excel_rows = []
        self._refreshing_excel = True
        try:self._excel_table.Rows.Clear()
        finally:self._refreshing_excel = False
        self._excel_plan = {'ready':[], 'errors':[], 'skipped':[], 'rows':[]}
        self.UI_excel_message.Text = message
        self._update_status()

    def _selected_excel_records(self):
        selected = {int(r['ExcelRow']): bool(r['Use']) for r in self._excel_table.Rows}
        rows = []
        for original in self._excel_rows:
            row = dict(original)
            row['use'] = selected.get(row['row'],False)
            rows.append(row)
        return rows

    def _refresh_excel_preview(self):
        if self._refreshing_excel:
            return
        self._refreshing_excel = True
        try:
            self._excel_plan = sheet_creation.preflight(doc, self._selected_excel_records())
            statuses = {r['row']:r['status'] for r in self._excel_plan['rows']}
            for row in self._excel_table.Rows:
                row['Status'] = statuses.get(int(row['ExcelRow']), '')
        finally:
            self._refreshing_excel = False
        self._update_status()

    def _excel_row_changed(self, sender, e):
        if self._ui_ready and not self._refreshing_excel:
            self._refresh_excel_preview()

    def _create_remove_icon_button(self, outer_border):
        btn = Button()
        btn.Content = u"\u2715"
        btn.Width = 22
        btn.Height = 22
        btn.Padding = Thickness(0)
        btn.Margin = Thickness(0, 6, 6, 0)
        btn.Cursor = Cursors.Hand
        btn.Tag = outer_border
        btn.FontSize = 11
        btn.FontWeight = System.Windows.FontWeights.Bold
        btn.Foreground = brush(CLR_TEXT)
        btn.Background = brush(CLR_BG_INPUT)
        btn.BorderBrush = brush(CLR_ACCENT)
        btn.BorderThickness = Thickness(1)
        btn.HorizontalAlignment = HorizontalAlignment.Right
        btn.VerticalAlignment = VerticalAlignment.Top
        btn.Click += self._remove_card
        return btn

    def _create_sheet_card(self):
        """Card = Border > Grid > [StackPanel(labels + TextBoxes), remove button]."""
        outer = Border()
        outer.Tag = "sheet_card"
        outer.CornerRadius = CornerRadius(8)
        outer.Background = brush(CLR_BG_CARD)
        outer.BorderBrush = brush(CLR_BORDER)
        outer.BorderThickness = Thickness(1)
        outer.Margin = Thickness(0, 0, 10, 10)
        outer.MinWidth = 260

        stack = StackPanel()
        stack.Margin = Thickness(10, 8, 28, 10)

        lbl_row = DockPanel()
        lbl_row.Margin = Thickness(0, 0, 0, 3)

        num_lbl = TextBlock()
        num_lbl.Text = "Sheet Number"
        num_lbl.Width = 118
        num_lbl.Foreground = brush(CLR_ACCENT_LITE)
        num_lbl.FontSize = 10

        name_lbl = TextBlock()
        name_lbl.Text = "Sheet Name"
        name_lbl.Foreground = brush(CLR_ACCENT_LITE)
        name_lbl.FontSize = 10

        lbl_row.Children.Add(num_lbl)
        lbl_row.Children.Add(name_lbl)

        dock = DockPanel()

        num_box = TextBox()
        num_box.Text = "A-001"
        num_box.Width = 110
        num_box.Margin = Thickness(0, 0, 8, 0)
        num_box.SetValue(System.Windows.Controls.DockPanel.DockProperty,
                         System.Windows.Controls.Dock.Left)

        name_box = TextBox()
        name_box.Text = "Sheet Name"

        dock.Children.Add(num_box)
        dock.Children.Add(name_box)

        stack.Children.Add(lbl_row)
        stack.Children.Add(dock)

        root = Grid()
        root.Children.Add(stack)
        root.Children.Add(self._create_remove_icon_button(outer))

        outer.Child = root
        return outer

    # properties
    @property
    def sheet_cards(self):
        return [c for c in self.UI_sheet_grid.Children
                if isinstance(c, Border) and c.Tag == "sheet_card"]

    @property
    def selected_title_block(self):
        item = self.UI_combo_title_blocks.SelectedItem
        return item.Tag if item else None

    # event handlers
    def UIe_header_btn_close(self, sender, e):
        self.confirmed = False
        self.Close()

    def UIe_header_drag(self, sender, e):
        if e.LeftButton == MouseButtonState.Pressed:
            self.DragMove()

    def UIe_title_block_changed(self, sender, e):
        self._update_status()

    def UIe_add_sheet_card(self, sender, e):
        card = self._create_sheet_card()
        grid = self.UI_sheet_grid
        idx  = max(0, grid.Children.Count - 1)   # insert before the [+] tile
        grid.Children.Insert(idx, card)
        self._update_status()

    def _remove_card(self, sender, e):
        self.UI_sheet_grid.Children.Remove(sender.Tag)
        self._update_status()

    def UIe_btn_run(self, sender, e):
        tb = self.selected_title_block
        if tb is None:
            forms.alert("Please select a Title Block first.", exitscript=False)
            return
        if self.input_mode == 'excel':
            self.UI_excel_grid.CommitEdit(DataGridEditingUnit.Cell, True)
            self.UI_excel_grid.CommitEdit(DataGridEditingUnit.Row, True)
            self._refresh_excel_preview()
            if self._excel_plan['errors']:
                first = self._excel_plan['errors'][0]
                forms.alert('Correct or uncheck the invalid rows first.\n\nExcel row {0}: {1}'.format(
                    first['row'],first['status']), title='Sheet Generator')
                return
            if not self._excel_plan['ready']:
                forms.alert('No new sheets are ready. Existing matches are skipped.', title='Sheet Generator')
                return
            self.sheet_records = self._selected_excel_records()
            self.sheet_data = [(r['number'],r['name']) for r in self._excel_plan['ready']]
            self.title_block_type = tb
            self.creation_mode = 'excel'
            self.confirmed = True
            self.Close()
            return
        if not self.sheet_cards:
            forms.alert("Please add at least one sheet card.", exitscript=False)
            return

        # collect everything now, so nothing touches WPF after the window closes
        data = []
        for card in self.sheet_cards:
            try:
                r = BorderSheetCardReader(card)
                data.append((r.sheet_number, r.sheet_name))
            except Exception:
                continue

        self.title_block_type = tb
        self.sheet_data       = data
        self.confirmed        = True
        self.Close()


# SHOW UI
try:
    UI = SheetGeneratorUI()
except Exception:
    import traceback
    output.print_md('**Error has occurred**')
    print(traceback.format_exc())
    script.exit()

if not UI.confirmed:
    script.exit()

sheet_data       = UI.sheet_data
title_block_type = UI.title_block_type


# CREATE SHEETS
report_data = []

if UI.creation_mode == 'excel':
    try:
        report_data = sheet_creation.create_excel_sheets(doc, title_block_type.Id, UI.sheet_records)
    except Exception as error:
        forms.alert('Excel sheet creation failed. No partial Excel batch is retained.\n\n'+unicode(error),
                    title='Sheet Generator')
        script.exit()
else:
    t = Transaction(doc, "Sheet Generator - Create Sheets")
    t.Start()
    try:
        with forms.ProgressBar(title="Creating Sheets...") as pb:
            total = len(sheet_data)
            for n, (s_num, s_name) in enumerate(sheet_data):
                pb.update_progress(n, total)
                if not s_num:
                    continue   # skip cards without a sheet number
                try:
                    new_sheet = ViewSheet.Create(doc, title_block_type.Id)
                    rename_sheet(new_sheet, s_name, s_num)
                    report_data.append(new_sheet)
                except Exception as ex:
                    output.print_md("Skipped card {}: `{}`".format(n + 1, ex))
        t.Commit()
    except Exception as outer:
        t.RollBack()
        forms.alert("Sheet creation failed - all changes rolled back.\n\n{}".format(outer),
                    title="Sheet Generator")
        script.exit()


# REPORT WINDOW
class SheetReportUI(Window):
    """Report window - click any row to open that sheet."""
    def __init__(self, sheets):
        path_xaml = os.path.join(PATH_SCRIPT, 'SheetReportUI.xaml')
        wpf.LoadComponent(self, path_xaml)
        self._populate(sheets)
        self.ShowDialog()

    def _populate(self, sheets):
        stack = self.UI_main_stack
        stack.Children.Clear()

        for sheet in sheets:
            b              = Border()
            b.Padding      = Thickness(14, 8, 14, 8)
            b.Margin       = Thickness(2, 3, 2, 0)
            b.CornerRadius = CornerRadius(6)
            b.Background   = brush(CLR_BG_CARD)
            b.BorderBrush  = brush(CLR_BORDER)
            b.BorderThickness = Thickness(1)
            b.Cursor       = Cursors.Hand
            b.Tag          = sheet
            b.MouseDown   += self._open_sheet

            row = StackPanel()
            row.Orientation = Orientation.Horizontal

            num_tb            = TextBlock()
            num_tb.Text       = sheet.SheetNumber + "   "
            num_tb.Foreground = brush(CLR_ACCENT_LITE)
            num_tb.FontWeight = System.Windows.FontWeights.Bold
            num_tb.FontSize   = 12

            name_tb            = TextBlock()
            name_tb.Text       = sheet.Name
            name_tb.Foreground = brush(CLR_TEXT)
            name_tb.FontSize   = 12

            row.Children.Add(num_tb)
            row.Children.Add(name_tb)
            b.Child = row
            stack.Children.Add(b)

        n = len(sheets)
        self.UI_status_count.Text = "{} sheet{} created".format(n, "" if n == 1 else "s")

    def _open_sheet(self, sender, e):
        try:
            __revit__.ActiveUIDocument.ActiveView = sender.Tag
        except Exception:
            pass

    def UIe_header_drag(self, sender, e):
        if e.LeftButton == MouseButtonState.Pressed:
            self.DragMove()

    def button_close(self, sender, e):
        self.Close()


if report_data:
    output.print_md("### {} Sheet(s) Created Successfully".format(len(report_data)))
    SheetReportUI(report_data)
else:
    output.print_md("### No sheets were created.")
