"""Headless interaction tests for the main window and grid (real Qt events)."""
import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from tabrix.engine.address import CellRange


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("TABRIX_HOME", str(tmp_path))
    from tabrix.app import bootstrap
    from tabrix.ui.main_window import MainWindow
    ctx = bootstrap()
    ctx.config.set("general.confirm_on_close", False)
    w = MainWindow(ctx)
    w.resize(1100, 700)
    w.show()
    QTest.qWaitForWindowExposed(w)
    w.grid.setFocus()
    yield w
    w.close()
    w.deleteLater()
    QApplication.processEvents()
    from PySide6.QtCore import QCoreApplication, QEvent
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def type_in(grid, text, key=Qt.Key_Return):
    QTest.keyClicks(grid, text[0])
    QTest.keyClicks(grid.editor, text[1:])
    QTest.keyClick(grid.editor, key)


def test_models_folders_created_empty(win, tmp_path):
    for e in ("standard", "lite"):
        assert (tmp_path / "models" / e).is_dir() and not any((tmp_path / "models" / e).iterdir())


def test_typing_enter_formula_and_undo(win):
    g, s = win.grid, win.current_sheet
    type_in(g, "40")
    type_in(g, "2")
    assert g.sel.active == (2, 0)
    type_in(g, "=A1+A2")
    assert s.value(2, 0) == 42 and s.get(2, 0).formula == "=A1+A2"
    QTest.keyClick(g, Qt.Key_Z, Qt.ControlModifier)
    assert s.get(2, 0) is None
    QTest.keyClick(g, Qt.Key_Y, Qt.ControlModifier)
    assert s.value(2, 0) == 42


def test_tab_moves_right_and_arrows(win):
    g = win.grid
    type_in(g, "a", Qt.Key_Tab)
    assert g.sel.active == (0, 1)
    QTest.keyClick(g, Qt.Key_Down)
    QTest.keyClick(g, Qt.Key_Right, Qt.ShiftModifier)
    assert g.sel.current == CellRange(1, 1, 1, 2)
    QTest.keyClick(g, Qt.Key_Home, Qt.ControlModifier)
    assert g.sel.active == (0, 0)


def test_bad_formula_is_rejected(win, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    shown = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: shown.append(a[2]))
    g = win.grid
    type_in(g, "=SUM(1,")
    assert shown and "problem with this formula" in shown[0]
    assert g.editing is not None  # stays in edit mode so the user can fix it
    QTest.keyClick(g.editor, Qt.Key_Escape)
    assert g.editing is None and win.current_sheet.get(0, 0) is None


def test_copy_paste_and_delete(win):
    g, s = win.grid, win.current_sheet
    type_in(g, "5")
    g.select_cell(0, 1)
    type_in(g, "=A1*2")
    g.select_cell(0, 1)
    win.act_copy.trigger()
    assert QGuiApplication.clipboard().text().strip() == "10"
    g.select_cell(1, 1)
    win.act_paste.trigger()
    assert s.get(1, 1).formula == "=A2*2"
    g.select_cell(1, 1)
    QTest.keyClick(g, Qt.Key_Delete)
    assert s.get(1, 1) is None


def test_click_and_point_mode(win):
    g, s = win.grid, win.current_sheet
    s_rect = g.cell_rect(3, 2)
    QTest.mouseClick(g.viewport(), Qt.LeftButton, Qt.NoModifier, s_rect.center())
    assert g.sel.active == (3, 2)
    QTest.keyClicks(g, "=")
    QTest.mouseClick(g.viewport(), Qt.LeftButton, Qt.NoModifier, g.cell_rect(0, 0).center())
    assert g.editor.text() == "=A1"
    QTest.keyClick(g.editor, Qt.Key_Return)
    assert s.get(3, 2).formula == "=A1"


def test_formula_bar_and_name_box(win):
    g, fb, s = win.grid, win.formula_bar, win.current_sheet
    fb.name_box.setText("C5")
    fb.name_box.returnPressed.emit()
    assert g.sel.active == (4, 2)
    fb.edit.setFocus()
    QTest.keyClicks(fb.edit, "hello")
    QTest.keyClick(fb.edit, Qt.Key_Return)
    assert s.value(4, 2) == "hello"


def test_sheets_add_switch(win):
    win.act_new_sheet.trigger()
    assert len(win.doc.wb.sheets) == 2 and win.sheet_index == 1
    type_in(win.grid, "x")
    win.switch_sheet(0)
    assert win.grid.sheet is win.doc.wb.sheets[0] and win.doc.wb.sheets[1].value(0, 0) == "x"


def test_save_and_reopen(win, tmp_path):
    type_in(win.grid, "123")
    path = tmp_path / "t.xlsx"
    assert win._save_to(path)
    assert not win.doc.modified
    win.open_path(path, confirm=False)
    assert win.current_sheet.value(0, 0) == 123


def test_column_resize_is_undoable(win):
    g, s = win.grid, win.current_sheet
    x = g.col_x(1) - 1
    y = g.header_h // 2
    QTest.mousePress(g.viewport(), Qt.LeftButton, Qt.NoModifier, QPoint(x, y))
    QTest.mouseMove(g.viewport(), QPoint(x + 40, y))
    QTest.mouseRelease(g.viewport(), Qt.LeftButton, Qt.NoModifier, QPoint(x + 40, y))
    assert s.col_width(0) > 90
    win.act_undo.trigger()
    assert s.col_width(0) == 64


# ---------------------------------------------------------------- ribbon / Home tab / commands
def test_ribbon_present_with_home_tab(win):
    assert win.ribbon.isVisible()
    assert win.home_tab is not None
    assert win.ribbon.file_btn.text() == "File"


def test_bold_shortcut_and_ribbon_sync(win):
    g, s = win.grid, win.current_sheet
    type_in(g, "hello", Qt.Key_Up)
    QTest.keyClick(g, Qt.Key_B, Qt.ControlModifier)
    assert s.get(0, 0).style.bold
    assert win.cmds.bold.isChecked()
    QTest.keyClick(g, Qt.Key_Z, Qt.ControlModifier)
    assert not s.get(0, 0).style.bold
    assert not win.cmds.bold.isChecked()
    win.cmds.italic.trigger()
    assert s.get(0, 0).style.italic


def test_number_format_and_decimals(win):
    g, s = win.grid, win.current_sheet
    type_in(g, "0.256", Qt.Key_Up)
    win.cmds.percent.trigger()
    assert s.get(0, 0).style.number_format == "0%"
    win.cmds.dec_more.trigger()
    assert s.get(0, 0).style.number_format == "0.0%"
    idx = win.home_tab.numfmt_box.currentIndex()
    assert win.home_tab.numfmt_box.itemData(idx) == "0.0%"


def test_font_size_from_ribbon(win):
    s = win.current_sheet
    win.cmds.set_font_size("16")
    assert s.get(0, 0).style.font_size == 16
    win.cmds.set_font_size("abc")  # ignored, no crash
    assert s.get(0, 0).style.font_size == 16


def test_autosum_selection(win):
    g, s = win.grid, win.current_sheet
    for t in ("1", "2", "3"):
        type_in(g, t)
    g.select_range(CellRange(0, 0, 2, 0), (0, 0))
    win.cmds.autosum.trigger()
    assert s.get(3, 0).formula == "=SUM(A1:A3)" and s.value(3, 0) == 6
    win.doc.undo.undo()
    assert s.get(3, 0) is None


def test_autosum_single_cell_starts_edit(win):
    g = win.grid
    for t in ("4", "5"):
        type_in(g, t)
    win.cmds.autosum.trigger()
    assert g.editing and g.editor.text() == "=SUM(A1:A2)"
    QTest.keyClick(g.editor, Qt.Key_Return)
    assert win.current_sheet.value(2, 0) == 9


def test_insert_delete_rows_rewrites_formulas(win):
    g, s = win.grid, win.current_sheet
    type_in(g, "7")
    type_in(g, "=A1*2")
    g.select_cell(0, 0)
    win.cmds.insert_rows.trigger()
    assert s.value(1, 0) == 7 and s.get(2, 0).formula == "=A2*2"
    win.cmds.delete_rows.trigger()
    assert s.get(1, 0).formula == "=A1*2"


def test_context_menus_build(win):
    titles = lambda m: [a.text() for a in m.actions()]  # noqa: E731
    cell = titles(win.cmds.context_menu("cells"))
    assert "Insert" in cell and "Sort" in cell
    assert "Insert Sheet Columns" in titles(win.cmds.context_menu("colhdr"))
    assert "Insert Sheet Rows" in titles(win.cmds.context_menu("rowhdr"))


def test_format_painter(win):
    g, s = win.grid, win.current_sheet
    type_in(g, "a", Qt.Key_Up)
    win.cmds.bold.trigger()
    win.cmds.fill_color.trigger()
    win.cmds.format_painter.trigger()
    assert win.cmds.painter_source is not None
    r = g.cell_rect(0, 2)
    QTest.mouseClick(g.viewport(), Qt.LeftButton, Qt.NoModifier, r.center())
    assert win.cmds.painter_source is None
    assert s.get(0, 2).style.bold
    # Esc cancels an armed painter
    win.cmds.format_painter.trigger()
    QTest.keyClick(g, Qt.Key_Escape)
    assert win.cmds.painter_source is None and not win.cmds.format_painter.isChecked()


def test_ribbon_collapse_toggle(win):
    win.act_toggle_ribbon.trigger()
    assert win.ribbon.collapsed
    win.act_toggle_ribbon.trigger()
    assert not win.ribbon.collapsed


def test_dark_theme_switch_keeps_ribbon(win):
    win.apply_theme("dark")
    win.apply_theme("light")
    assert win.ribbon.isVisible()
