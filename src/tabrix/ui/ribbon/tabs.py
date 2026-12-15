"""Insert, Page Layout, Formulas, Data, Review and View ribbon tabs.

Only controls that perform a working operation are shown; features that are
not implemented yet (printing, page setup, pivot tables...) are left out
rather than shown as dead buttons.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtWidgets import QCheckBox, QMenu

from tabrix.engine.formula.functions import categories

from ..icons import icon
from .ribbon import RibbonBar, large_button, menu_button, small_button

if TYPE_CHECKING:
    from ..commands import SheetCommands
    from ..features import Features
    from ..main_window import MainWindow


def _check(action) -> QCheckBox:
    """A checkbox bound to a checkable action (Excel's "Show" group style)."""
    cb = QCheckBox(action.text())
    cb.setChecked(action.isChecked())
    cb.clicked.connect(lambda _=False: action.trigger())
    action.toggled.connect(lambda v: (cb.blockSignals(True), cb.setChecked(v), cb.blockSignals(False)))
    action.changed.connect(lambda: (cb.blockSignals(True), cb.setChecked(action.isChecked()),
                                    cb.blockSignals(False)))
    return cb


def build_tabs(ribbon: RibbonBar, win: "MainWindow", c: "SheetCommands", f: "Features") -> None:
    # ---------------------------------------------------------------- Insert
    page = ribbon.add_page("Insert")
    g = page.add_group("Charts")
    for kind in ("column", "bar", "line"):
        g.add_large(large_button(f.charts[kind], f.charts[kind].text().replace("Clustered ", "")))
    for kind in ("area", "pie", "scatter"):
        g.add_small(small_button(f.charts[kind], True))
    g.end_column()
    g = page.add_group("Functions")
    g.add_large(large_button(f.insert_function, "Function"))
    g = page.add_group("Notes")
    g.add_large(large_button(c.edit_note, "Note"))
    g = page.add_group("Cells & Sheets")
    g.add_small(small_button(c.insert_rows, True))
    g.add_small(small_button(c.insert_cols, True))
    g.add_small(small_button(win.act_new_sheet, True))
    g.end_column()

    # ---------------------------------------------------------------- Page Layout
    page = ribbon.add_page("Page Layout")
    g = page.add_group("Themes")
    theme_menu = QMenu(win)
    for a in (f.theme_light, f.theme_dark, f.theme_system):
        theme_menu.addAction(a)
    g.add_large(menu_button("Themes", "palette", theme_menu, large=True))
    g = page.add_group("Sheet Options")
    g.add_small(_check(f.gridlines), rows=2)
    g.add_small(_check(f.headings), rows=2)
    g.end_column()
    g = page.add_group("Cell Size")
    g.add_small(small_button(c.col_width, True))
    g.add_small(small_button(c.row_height, True))
    g.add_small(small_button(c.autofit_cols, True))
    g.end_column()
    g = page.add_group("Sheet")
    sheet_menu = QMenu(win)
    sheet_menu.addAction("Rename Sheet…", lambda: win.rename_sheet(win.sheet_index))
    sheet_menu.addAction("Tab Color…", lambda: win.tab_color(win.sheet_index))
    sheet_menu.addAction("Duplicate Sheet", lambda: win.duplicate_sheet(win.sheet_index))
    g.add_large(menu_button("Sheet", "sheet", sheet_menu, large=True))

    # ---------------------------------------------------------------- Formulas
    page = ribbon.add_page("Formulas")
    g = page.add_group("Function Library")
    g.add_large(large_button(f.insert_function, "Insert Function"))
    sum_menu = QMenu(win)
    for name, label in (("SUM", "Sum"), ("AVERAGE", "Average"), ("COUNT", "Count Numbers"), ("MAX", "Max"),
                        ("MIN", "Min")):
        sum_menu.addAction(label, lambda n=name: c.autosum_fn(n))
    g.add_large(large_button(c.autosum, "AutoSum", sum_menu))
    cats = categories()
    order = [k for k in ("Math", "Statistical", "Logical", "Text", "Date & Time", "Lookup & Reference",
                         "Information") if k in cats] + sorted(k for k in cats if k not in (
                             "Math", "Statistical", "Logical", "Text", "Date & Time", "Lookup & Reference",
                             "Information"))
    icons = {"Logical": "binary", "Text": "type", "Date & Time": "calendar", "Lookup & Reference": "search",
             "Math": "square-sigma", "Statistical": "chart-column", "Information": "info"}
    for i, cat in enumerate(order):
        m = QMenu(win)
        for spec in cats[cat]:
            a = m.addAction(spec.name, lambda n=spec.name: f.insert_function_text(n))
            a.setToolTip(f"{spec.signature}\n{spec.description}")
        m.setToolTipsVisible(True)
        m.addSeparator()
        m.addAction("Insert Function…", lambda cat=cat: f.insert_function_dialog(cat))
        g.add_small(menu_button(cat, icons.get(cat, "square-function"), m))
    g.end_column()
    g = page.add_group("Formula Auditing")
    g.add_small(small_button(f.show_formulas, True))
    err_menu = QMenu(win)
    err_menu.aboutToShow.connect(lambda: _fill_circular_menu(win, err_menu))
    g.add_small(menu_button("Error Checking", "circle-alert", err_menu))
    g.end_column()
    g = page.add_group("Calculation")
    g.add_large(large_button(f.calc_now, "Calculate Now"))

    # ---------------------------------------------------------------- Data
    page = ribbon.add_page("Data")
    g = page.add_group("Get Data")
    g.add_large(large_button(f.import_csv, "From Text/CSV"))
    g = page.add_group("Sort & Filter")
    g.add_small(small_button(c.sort_az))
    g.add_small(small_button(c.sort_za))
    g.end_column()
    g.add_large(large_button(f.custom_sort, "Sort"))
    g.add_large(large_button(f.filter, "Filter"))
    g.add_small(small_button(f.clear_filter, True))
    g.add_small(small_button(f.reapply, True))
    g.end_column()
    g = page.add_group("Data Tools")
    g.add_large(large_button(f.remove_dups, "Remove Duplicates"))

    # ---------------------------------------------------------------- Review
    page = ribbon.add_page("Review")
    g = page.add_group("Proofing")
    g.add_large(large_button(f.stats, "Workbook Statistics"))
    g = page.add_group("Find")
    g.add_large(large_button(f.find, "Find"))
    g.add_large(large_button(f.replace, "Replace"))
    g = page.add_group("Notes")
    g.add_large(large_button(c.edit_note, "New Note"))
    g.add_small(small_button(c.delete_note, True))
    g.add_small(small_button(f.prev_note, True))
    g.add_small(small_button(f.next_note, True))
    g.end_column()

    # ---------------------------------------------------------------- View
    page = ribbon.add_page("View")
    g = page.add_group("Show")
    for a in (f.gridlines, f.headings, f.formula_bar, f.status_bar):
        g.add_small(_check(a), rows=2)
    g.end_column()
    g = page.add_group("Zoom")
    g.add_large(large_button(f.zoom_dialog, "Zoom"))
    g.add_large(large_button(f.zoom_100, "100%"))
    g.add_large(large_button(f.zoom_sel, "Zoom to Selection"))
    g = page.add_group("Appearance")
    g.add_small(small_button(f.theme_light, True))
    g.add_small(small_button(f.theme_dark, True))
    g.add_small(small_button(f.full_screen, True))
    g.end_column()
    g = page.add_group("TABRIX AI")
    g.add_large(large_button(f.ai_panel, "TABRIX AI"))
    g.add_large(large_button(f.ai_models, "AI Models"))


def _fill_circular_menu(win: "MainWindow", menu: QMenu) -> None:
    menu.clear()
    wb = win.doc.wb
    keys = sorted(wb.circular_cells)
    if not keys:
        a = menu.addAction(icon("badge-check"), "No circular references")
        a.setEnabled(False)
        return
    menu.addSection("Circular References")
    for key in keys[:30]:
        sid, r, c = key
        menu.addAction(wb.describe_key(key), lambda s=sid, rr=r, cc=c: _goto(win, s, rr, cc))


def _goto(win: "MainWindow", sheet_id: int, r: int, c: int) -> None:
    sheet = win.doc.wb.sheet_by_id(sheet_id)
    if sheet is None:
        return
    win.switch_sheet(win.doc.wb.sheets.index(sheet))
    win.grid.select_cell(r, c)
