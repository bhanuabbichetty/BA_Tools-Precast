# -*- coding: utf-8 -*-
"""
Set Comment Values  -  BA Tools
===============================
Filter by category / level, tick ANY NUMBER of types, and assign Comments values
to all of them in one run.

Crash-safe workflow:
  1. The dialog only collects choices (no model edits inside UI handlers).
  2. After the dialog closes, one Transaction writes every comment on the main
     thread, swallows warnings, verifies each value by reading it
     back, and reports the real reason for any element that could not be set.
"""
__title__ = 'Set Comment\nValues'
__doc__ = 'Assign Comments values to many types at once (category / level filters)'

import os
import re
import clr
clr.AddReference("PresentationCore")
clr.AddReference("PresentationFramework")
clr.AddReference("WindowsBase")

from System.Windows import (Thickness, CornerRadius, HorizontalAlignment,
                            VerticalAlignment, GridLength, GridUnitType,
                            TextTrimming, FontWeights, Visibility)
from System.Windows.Controls import (Grid, ColumnDefinition, TextBlock, TextBox,
                                     CheckBox, Border)
from System.Windows.Input import MouseButtonState
from System.Windows.Media import SolidColorBrush, ColorConverter

from Autodesk.Revit.DB import (FilteredElementCollector, BuiltInParameter,
                               BuiltInCategory, CategoryType, ElementId, Level,
                               LocationPoint, LocationCurve, Transaction,
                               TransactionStatus, IFailuresPreprocessor,
                               FailureSeverity, FailureProcessingResult,
                               WorksharingUtils, CheckoutStatus, XYZ)
from pyrevit import revit, script, forms

doc = revit.doc
output = script.get_output()

CLR_BLUE   = "#59BAFF"
CLR_TEXT   = "#DCDCEC"
CLR_MUTED  = "#A0A0C0"
CLR_PEACH  = "#F2B77C"
CLR_CARD   = "#0E0E1A"
CLR_BORDER = "#252535"
CLR_ERR    = "#FF8A80"

ARROW = u"\u2192"
DOTS  = u"\u2026"


def brush(hex_color):
    return SolidColorBrush(ColorConverter.ConvertFromString(hex_color))


def eid(x):
    """Element id as int (works on old and new Revit API)."""
    try:
        return int(x.Value)
    except Exception:
        return int(x.IntegerValue)


def name_of(e, fallback=""):
    try:
        n = e.Name
        if n:
            return n
    except Exception:
        pass
    try:
        p = e.get_Parameter(BuiltInParameter.SYMBOL_NAME_PARAM)
        if p and p.HasValue:
            return p.AsString() or fallback
    except Exception:
        pass
    return fallback


def get_comment_param(e):
    p = e.get_Parameter(BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
    if p is None:
        p = e.LookupParameter("Comments")
    return p


def current_comment(e):
    try:
        p = get_comment_param(e)
        if p and p.HasValue:
            return p.AsString() or ""
    except Exception:
        pass
    return ""


def current_mark(e):
    for getter in (lambda: e.get_Parameter(BuiltInParameter.ALL_MODEL_MARK),
                   lambda: e.LookupParameter("Mark")):
        try:
            p = getter()
            if p is None:
                continue
            v = p.AsString()
            if not v:
                v = p.AsValueString()
            if v and v.strip():
                return v.strip()
        except Exception:
            continue
    return ""


# ==============================================================================
# DATA COLLECTION
# ==============================================================================
LEVEL_PARAMS = [getattr(BuiltInParameter, n, None) for n in (
    "FAMILY_LEVEL_PARAM", "SCHEDULE_LEVEL_PARAM",
    "INSTANCE_SCHEDULE_ONLY_LEVEL_PARAM", "INSTANCE_REFERENCE_LEVEL_PARAM",
    "WALL_BASE_CONSTRAINT")]
LEVEL_PARAMS = [p for p in LEVEL_PARAMS if p is not None]
NO_LEVEL = -1


def level_key(el):
    try:
        lid = el.LevelId
        if lid is not None and lid != ElementId.InvalidElementId:
            return eid(lid)
    except Exception:
        pass
    for bip in LEVEL_PARAMS:
        try:
            p = el.get_Parameter(bip)
            if p and p.HasValue:
                v = p.AsElementId()
                if v is not None and v != ElementId.InvalidElementId:
                    return eid(v)
        except Exception:
            continue
    return NO_LEVEL


class Group(object):
    """All elements of one (category, family, type)."""
    def __init__(self, key, cat, fam, typ):
        self.key = key
        self.cat = cat
        self.fam = fam
        self.typ = typ
        self.by_level = {}

    def elements(self, level_filter):
        if level_filter is None:
            out = []
            for lst in self.by_level.values():
                out.extend(lst)
            return out
        return list(self.by_level.get(level_filter, []))


def collect_groups():
    groups = {}
    type_cache = {}
    links_id = int(BuiltInCategory.OST_RvtLinks)
    col = (FilteredElementCollector(doc)
           .WhereElementIsNotElementType()
           .WhereElementIsViewIndependent())
    for el in col:
        try:
            cat = el.Category
            if cat is None or cat.CategoryType != CategoryType.Model:
                continue
            if eid(cat.Id) == links_id:
                continue
            if el.get_Parameter(BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS) is None:
                continue
            tid = el.GetTypeId()
            if tid is None or tid == ElementId.InvalidElementId:
                continue
            t_int = eid(tid)
            if t_int not in type_cache:
                typ = doc.GetElement(tid)
                tname = name_of(typ, "Type {}".format(t_int))
                try:
                    fam = typ.FamilyName
                except Exception:
                    fam = ""
                if not fam:
                    fam = cat.Name
                type_cache[t_int] = (fam, tname)
            fam, tname = type_cache[t_int]
            key = (cat.Name, t_int)
            g = groups.get(key)
            if g is None:
                g = Group(key, cat.Name, fam, tname)
                groups[key] = g
            g.by_level.setdefault(level_key(el), []).append(el)
        except Exception:
            continue
    return sorted(groups.values(), key=lambda g: (g.cat.lower(), g.fam.lower(), g.typ.lower()))


def get_levels():
    return sorted(FilteredElementCollector(doc).OfClass(Level).ToElements(),
                  key=lambda l: l.Elevation)


# ==============================================================================
# DIALOG  -  pure UI, the only Revit calls are read-only
# ==============================================================================
COL_WIDTHS = [34, 140, 0, 55, 150, 170, 190]     # 0 = star column
METHODS = [
    "Single value  (same mark for all)",
    "Sequential numbers  (prefix / suffix)",
    "Per-type value  (one value per type row)",
    "From Mark  (per-type prefix + -001 from Mark)",
]
ORDERS = [
    "By type, then Element Id",
    "Element Id",
    "Position  X then Y",
    "Position  Y then X",
    "Position  Z (bottom to top)",
]
SCOPES = [
    "Continuous across all selected types",
    "Restart for each type",
]


class RowUI(object):
    pass


class SetCommentWindow(forms.WPFWindow):

    def __init__(self, xaml_path, groups, levels):
        forms.WPFWindow.__init__(self, xaml_path)
        self._loading = True
        self.groups = groups
        self.levels = levels
        self.rows = []
        self.checked = set()
        self.values = {}
        self.plan = []
        self.result = None
        self._cmt_cache = {}
        self._mk_cache = {}
        self._loc_cache = {}

        # filters
        self.cmbCategory.Items.Add("All categories")
        for c in sorted(set(g.cat for g in groups)):
            self.cmbCategory.Items.Add(c)
        self.cmbCategory.SelectedIndex = 0

        self.level_keys = [None]
        self.cmbLevel.Items.Add("All levels")
        used_levels = set()
        for g in groups:
            used_levels.update(g.by_level.keys())
        for lv in levels:
            self.level_keys.append(eid(lv.Id))
            self.cmbLevel.Items.Add(name_of(lv, "Level"))
        if NO_LEVEL in used_levels:
            self.level_keys.append(NO_LEVEL)
            self.cmbLevel.Items.Add("<No level>")
        self.cmbLevel.SelectedIndex = 0

        # assignment options
        for m in METHODS:
            self.cmbMethod.Items.Add(m)
        for o in ORDERS:
            self.cmbOrder.Items.Add(o)
        for s in SCOPES:
            self.cmbScope.Items.Add(s)
        self.cmbMethod.SelectedIndex = 1
        self.cmbOrder.SelectedIndex = 0
        self.cmbScope.SelectedIndex = 0

        # events
        self.btnClose.Click += self._on_close
        self.HeaderDrag.MouseLeftButtonDown += self._on_drag
        self.btnSelectAll.Click += self._on_select_all
        self.btnClearSel.Click += self._on_clear
        self.btnApply.Click += self._on_apply
        self.cmbCategory.SelectionChanged += lambda s, e: self._rebuild_rows()
        self.cmbLevel.SelectionChanged += lambda s, e: self._rebuild_rows()
        self.txtSearch.TextChanged += lambda s, e: self._rebuild_rows()
        self.cmbMethod.SelectionChanged += lambda s, e: self._on_method()
        self.cmbOrder.SelectionChanged += lambda s, e: self._refresh()
        self.cmbScope.SelectionChanged += lambda s, e: self._refresh()
        for tb in (self.txtValue, self.txtPrefix, self.txtStart, self.txtStep,
                   self.txtDigits, self.txtSuffix):
            tb.TextChanged += lambda s, e: self._refresh()
        for cb in (self.chkOverwrite, self.chkAppendSeq):
            cb.Checked += lambda s, e: self._on_method()
            cb.Unchecked += lambda s, e: self._on_method()

        self._loading = False
        self._on_method(rebuild=False)
        self._rebuild_rows()

    # ── helpers ───────────────────────────────────────────────────────────────
    def _on_drag(self, sender, args):
        try:
            if args.LeftButton == MouseButtonState.Pressed:
                self.DragMove()
        except Exception:
            pass

    def _on_close(self, sender, args):
        self.result = None
        self.Close()

    def _mark(self, el):
        """Current COMMENT (legacy name)."""
        i = eid(el.Id)
        if i not in self._cmt_cache:
            self._cmt_cache[i] = current_comment(el)
        return self._cmt_cache[i]

    def _mk(self, el):
        i = eid(el.Id)
        if i not in self._mk_cache:
            self._mk_cache[i] = current_mark(el)
        return self._mk_cache[i]

    def _loc(self, el):
        i = eid(el.Id)
        if i in self._loc_cache:
            return self._loc_cache[i]
        p = XYZ(0, 0, 0)
        try:
            loc = el.Location
            if isinstance(loc, LocationPoint):
                p = loc.Point
            elif isinstance(loc, LocationCurve):
                p = loc.Curve.Evaluate(0.5, True)
            else:
                bb = el.get_BoundingBox(None)
                if bb is not None:
                    p = (bb.Min + bb.Max) * 0.5
        except Exception:
            pass
        self._loc_cache[i] = p
        return p

    def _sort_key(self, el, order, row_index):
        i = eid(el.Id)
        if order == 0:
            return (row_index, 0.0, 0.0, i)
        if order == 1:
            return (0, 0.0, 0.0, i)
        p = self._loc(el)
        if order == 2:
            return (0, round(p.X, 2), round(p.Y, 2), i)
        if order == 3:
            return (0, round(p.Y, 2), round(p.X, 2), i)
        return (0, round(p.Z, 2), round(p.X, 2), i)

    def _persist(self):
        for r in self.rows:
            try:
                if r.cb.IsChecked:
                    self.checked.add(r.group.key)
                else:
                    self.checked.discard(r.group.key)
                self.values[r.group.key] = r.tb_value.Text
            except Exception:
                pass

    # ── list building ─────────────────────────────────────────────────────────
    def _text(self, text, color=CLR_TEXT, bold=False, size=11):
        t = TextBlock()
        t.Text = text
        t.Foreground = brush(color)
        t.FontSize = size
        t.VerticalAlignment = VerticalAlignment.Center
        t.TextTrimming = TextTrimming.CharacterEllipsis
        t.ToolTip = text
        if bold:
            t.FontWeight = FontWeights.SemiBold
        return t

    def _current_marks_text(self, elems):
        marks = [self._mark(e) for e in elems]
        filled = sorted(set(m for m in marks if m))
        empty = len([m for m in marks if not m])
        if not filled:
            return "(empty)"
        txt = ", ".join(filled[:3]) + (" " + DOTS if len(filled) > 3 else "")
        if empty:
            txt += "  (+{} empty)".format(empty)
        return txt

    def _make_row(self, g, elems):
        r = RowUI()
        r.group = g
        r.elements = elems

        border = Border()
        border.CornerRadius = CornerRadius(6)
        border.Background = brush(CLR_CARD)
        border.BorderBrush = brush(CLR_BORDER)
        border.BorderThickness = Thickness(1)
        border.Margin = Thickness(0, 0, 0, 5)
        border.Padding = Thickness(0, 6, 0, 6)

        grid = Grid()
        for w in COL_WIDTHS:
            cd = ColumnDefinition()
            if w == 0:
                cd.Width = GridLength(1, GridUnitType.Star)
                cd.MinWidth = 180
            else:
                cd.Width = GridLength(w)
            grid.ColumnDefinitions.Add(cd)

        cb = CheckBox()
        cb.IsChecked = g.key in self.checked
        cb.HorizontalAlignment = HorizontalAlignment.Center
        cb.VerticalAlignment = VerticalAlignment.Center
        cb.Checked += lambda s, e: self._refresh()
        cb.Unchecked += lambda s, e: self._refresh()

        tb_cat = self._text(g.cat, CLR_MUTED)
        tb_typ = self._text("{} : {}".format(g.fam, g.typ), CLR_TEXT, bold=True)
        tb_qty = self._text(str(len(elems)), CLR_BLUE, bold=True)
        tb_cur = self._text(self._current_marks_text(elems), CLR_MUTED)

        tb_val = TextBox()
        tb_val.Text = self.values.get(g.key, "")
        tb_val.Height = 30
        tb_val.Padding = Thickness(6, 0, 6, 0)
        tb_val.FontSize = 12
        tb_val.VerticalContentAlignment = VerticalAlignment.Center
        tb_val.Margin = Thickness(0, 0, 10, 0)
        tb_val.VerticalAlignment = VerticalAlignment.Center
        tb_val.TextChanged += lambda s, e: self._refresh()

        tb_new = self._text("", CLR_BLUE)

        for col, el in enumerate((cb, tb_cat, tb_typ, tb_qty, tb_cur, tb_val, tb_new)):
            Grid.SetColumn(el, col)
            grid.Children.Add(el)

        border.Child = grid
        r.cb, r.tb_value, r.tb_new = cb, tb_val, tb_new
        r.border = border
        return r

    def _rebuild_rows(self):
        if self._loading:
            return
        self._persist()
        self._loading = True
        try:
            cat = self.cmbCategory.SelectedItem
            cat = str(cat) if cat is not None else "All categories"
            lidx = self.cmbLevel.SelectedIndex
            level_filter = self.level_keys[lidx] if 0 <= lidx < len(self.level_keys) else None
            search = (self.txtSearch.Text or "").strip().lower()

            self.pnlRows.Children.Clear()
            self.rows = []
            for g in self.groups:
                if cat != "All categories" and g.cat != cat:
                    continue
                if search and search not in "{} {} {}".format(g.cat, g.fam, g.typ).lower():
                    continue
                elems = g.elements(level_filter)
                if not elems:
                    continue
                r = self._make_row(g, elems)
                self.rows.append(r)
                self.pnlRows.Children.Add(r.border)
            self.txtEmpty.Visibility = Visibility.Collapsed if self.rows else Visibility.Visible
        finally:
            self._loading = False
        self._on_method(rebuild=False)
        self._refresh()

    # ── interaction ───────────────────────────────────────────────────────────
    def _on_select_all(self, sender, args):
        self._loading = True
        for r in self.rows:
            r.cb.IsChecked = True
        self._loading = False
        self._refresh()

    def _on_clear(self, sender, args):
        self._loading = True
        for r in self.rows:
            r.cb.IsChecked = False
        self._loading = False
        self._refresh()

    def _on_method(self, rebuild=True):
        m = self.cmbMethod.SelectedIndex
        append = bool(self.chkAppendSeq.IsChecked)
        seq = (m == 1) or (m == 2 and append)
        self.txtValue.IsEnabled = (m == 0)
        self.txtPrefix.IsEnabled = (m == 1)
        for c in (self.txtStart, self.txtStep, self.cmbOrder, self.cmbScope):
            c.IsEnabled = seq
        self.txtDigits.IsEnabled = seq or (m == 3)
        self.txtSuffix.IsEnabled = seq or (m == 3)
        self.chkAppendSeq.IsEnabled = (m == 2)
        for r in self.rows:
            r.tb_value.IsEnabled = (m in (2, 3))
        self._refresh()

    # ── plan ──────────────────────────────────────────────────────────────────
    def _build_plan(self):
        """Return (plan, row_info, error).  plan = [(element, row, new_mark)]."""
        sel = [r for r in self.rows if r.cb.IsChecked]
        if not sel:
            return [], {}, None

        method = self.cmbMethod.SelectedIndex
        order = max(0, self.cmbOrder.SelectedIndex)
        restart = self.cmbScope.SelectedIndex == 1
        overwrite = bool(self.chkOverwrite.IsChecked)
        append = bool(self.chkAppendSeq.IsChecked)

        try:
            start = int((self.txtStart.Text or "0").strip())
            step = int((self.txtStep.Text or "0").strip())
            digits = int((self.txtDigits.Text or "1").strip())
        except ValueError:
            return None, {}, "Start, step and min digits must be whole numbers."
        digits = max(digits, 1)
        prefix = self.txtPrefix.Text or ""
        suffix = self.txtSuffix.Text or ""
        value = (self.txtValue.Text or "").strip()

        if method == 0 and not value:
            return None, {}, "Enter the comment value."
        if method == 3 or (method == 2 and not append):
            for r in sel:
                if not (r.tb_value.Text or "").strip():
                    return None, {}, "Enter a prefix for every selected type (VALUE / PREFIX column)."

        todo, kept = [], []
        for r in sel:
            t, k = [], 0
            for e in r.elements:
                if overwrite or not self._mark(e):
                    t.append(e)
                else:
                    k += 1
            todo.append(t)
            kept.append(k)

        def mark_for(r, n):
            num = str(start + step * n).zfill(digits)
            if method == 0:
                return value
            if method == 1:
                return prefix + num + suffix
            base = (r.tb_value.Text or "").strip()
            return (base + num + suffix) if append else base

        plan = []
        self._no_mark = 0
        if method == 3:
            for ri, r in enumerate(sel):
                for e in todo[ri]:
                    mk = self._mk(e)
                    if not mk:
                        self._no_mark += 1
                        continue
                    rp = (r.tb_value.Text or "").strip()
                    m_ = re.search(r'(\d+)(?!.*\d)', mk)
                    if m_:
                        plan.append((e, r, rp + "-" + m_.group(1).zfill(3) + suffix))
                    else:
                        plan.append((e, r, rp + suffix))
        elif restart:
            for ri, r in enumerate(sel):
                lst = sorted(todo[ri], key=lambda e, ri=ri: self._sort_key(e, order, ri))
                for n, e in enumerate(lst):
                    plan.append((e, r, mark_for(r, n)))
        else:
            allp = []
            for ri, r in enumerate(sel):
                for e in todo[ri]:
                    allp.append((self._sort_key(e, order, ri), e, r))
            allp.sort(key=lambda x: x[0])
            for n, (k, e, r) in enumerate(allp):
                plan.append((e, r, mark_for(r, n)))

        per = {}
        for e, r, m in plan:
            per.setdefault(r.group.key, []).append(m)
        info = {}
        for ri, r in enumerate(sel):
            ms = per.get(r.group.key, [])
            if not ms:
                txt = "nothing to change"
            elif len(set(ms)) == 1:
                txt = ms[0] if len(ms) == 1 else "{}  (x{})".format(ms[0], len(ms))
            else:
                txt = "{}  {}  {}".format(ms[0], ARROW, ms[-1])
            if kept[ri]:
                txt += "   ({} kept)".format(kept[ri])
            info[r.group.key] = txt
        return plan, info, None

    def _refresh(self):
        if self._loading:
            return
        self._persist()
        plan, info, err = self._build_plan()
        n_sel = len([r for r in self.rows if r.cb.IsChecked])
        self.txtSelCount.Text = "{} type{} selected".format(n_sel, "" if n_sel == 1 else "s")

        for r in self.rows:
            if r.cb.IsChecked and err is None:
                r.tb_new.Text = info.get(r.group.key, "")
                r.tb_new.ToolTip = r.tb_new.Text
            else:
                r.tb_new.Text = ""

        if err:
            self.plan = []
            self.txtStatus.Text = err
            self.txtStatus.Foreground = brush(CLR_ERR)
            self.txtStatus2.Text = ""
            self.btnApply.IsEnabled = False
            return

        self.txtStatus.Foreground = brush(CLR_BLUE)
        self.plan = plan
        if n_sel == 0:
            self.txtStatus.Text = "Tick one or more types to begin."
            self.txtStatus2.Text = ""
            self.btnApply.IsEnabled = False
        elif not plan and self.cmbMethod.SelectedIndex == 3 and getattr(self, "_no_mark", 0):
            self.txtStatus.Text = "{} selected element(s) have no Mark value - set Marks first.".format(self._no_mark)
            self.txtStatus2.Text = ""
            self.btnApply.IsEnabled = False
        elif not plan:
            self.txtStatus.Text = "Nothing to change - all selected elements already have comments (or no Mark for method 4)."
            self.txtStatus2.Text = "Tick 'Overwrite existing comments' to replace them."
            self.btnApply.IsEnabled = False
        else:
            self.txtStatus.Text = "{} element{} across {} type{} will be updated".format(
                len(plan), "" if len(plan) == 1 else "s", n_sel, "" if n_sel == 1 else "s")
            self.txtStatus2.Text = "Undo with Ctrl+Z."
            self.btnApply.IsEnabled = True

    def _on_apply(self, sender, args):
        if not self.plan:
            return
        if not forms.alert("Apply comments to {} element(s)?".format(len(self.plan)),
                           yes=True, no=True, title="Confirm"):
            return
        self.result = [(e, m) for (e, r, m) in self.plan]
        self.Close()


# ==============================================================================
# APPLY  -  runs on the main thread after the dialog has closed
# ==============================================================================
class SwallowWarnings(IFailuresPreprocessor):
    """Warnings must not block or undo the commit."""
    def PreprocessFailures(self, accessor):
        try:
            for f in list(accessor.GetFailureMessages()):
                if f.GetSeverity() == FailureSeverity.Warning:
                    accessor.DeleteWarning(f)
        except Exception:
            pass
        return FailureProcessingResult.Continue


def set_comment(el, mark):
    """Set the Comments parameter. Returns None on success or a reason string."""
    p = get_comment_param(el)
    if p is None:
        return "Element has no Comments parameter"
    if p.IsReadOnly:
        return "Comments parameter is read-only"
    if doc.IsWorkshared:
        try:
            if WorksharingUtils.GetCheckoutStatus(doc, el.Id) == CheckoutStatus.OwnedByOtherUser:
                return "Element is owned by another user (workshared)"
        except Exception:
            pass
    ok = p.Set(mark)
    if ok is False:
        return "Revit rejected the value"
    if (p.AsString() or "") != mark:
        return "Value did not stick after setting"
    return None


def apply_comments(plan):
    success = 0
    failures = []
    t = Transaction(doc, "BA - Set Comment Values")
    t.Start()
    try:
        opts = t.GetFailureHandlingOptions()
        opts.SetFailuresPreprocessor(SwallowWarnings())
        t.SetFailureHandlingOptions(opts)
        for el, mark in plan:
            try:
                reason = set_comment(el, mark)
            except Exception as ex:
                reason = str(ex)
            if reason is None:
                success += 1
            else:
                failures.append((el, mark, reason))
        status = t.Commit()
        if status != TransactionStatus.Committed:
            forms.alert("Revit did not commit the changes ({}).".format(status),
                        title="Set Comment Values")
            return 0, failures
    except Exception as outer:
        t.RollBack()
        forms.alert("Critical error - all changes rolled back.\n\n{}".format(outer),
                    title="Set Comment Values")
        return 0, failures
    return success, failures


# ==============================================================================
# MAIN
# ==============================================================================
if doc.IsFamilyDocument:
    forms.alert("Open a project, not a family.", title="Set Comment Values", exitscript=True)

xaml_path = os.path.join(os.path.dirname(__file__), "SetCommentValues.xaml")
if not os.path.exists(xaml_path):
    forms.alert("SetCommentValues.xaml not found:\n{}".format(xaml_path),
                title="Missing File", exitscript=True)

groups = collect_groups()
if not groups:
    forms.alert("No model elements with a Comments parameter were found.",
                title="Set Comment Values", exitscript=True)

win = SetCommentWindow(xaml_path, groups, get_levels())
win.ShowDialog()

if not win.result:
    script.exit()

ok_count, failed = apply_comments(win.result)

output.print_md("## Comment Value Manager")
output.print_md("**Comments set:** {}   |   **Could not set:** {}".format(ok_count, len(failed)))
if failed:
    output.print_table(
        table_data=[[output.linkify(el.Id), m, why] for (el, m, why) in failed],
        columns=["Element", "Intended comment", "Reason"],
        title="Not changed")

msg = "Comments set on {} element(s).".format(ok_count)
if failed:
    msg += "\n{} could not be changed - see the pyRevit output window for the reason.".format(len(failed))
forms.alert(msg, title="Set Comment Values")