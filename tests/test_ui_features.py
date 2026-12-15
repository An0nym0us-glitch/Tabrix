"""Headless tests for dialogs, ribbon tabs, charts, settings and the AI panel."""
import hashlib
import json

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from tabrix.ai.model_manager import NO_MODEL_MESSAGE
from tabrix.ai.runtime import GenerationResult, InferenceBackend, LoadedModel
from tabrix.ai.runtime.registry import register_backend, unregister_backend
from tabrix.engine.address import CellRange


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("TABRIX_HOME", str(tmp_path))
    # never block on modal message boxes in tests
    for name in ("information", "warning", "critical"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(lambda *a, **k: QMessageBox.Ok))
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    from tabrix.app import bootstrap
    from tabrix.ui.main_window import MainWindow
    ctx = bootstrap()
    ctx.config.set("general.confirm_on_close", False)
    w = MainWindow(ctx)
    w.resize(1200, 760)
    w.show()
    QTest.qWaitForWindowExposed(w)
    w.grid.setFocus()
    yield w
    w.close()
    w.deleteLater()
    QApplication.processEvents()
    from PySide6.QtCore import QCoreApplication, QEvent
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def fill(win, rows, r0=0, c0=0):
    for r, row in enumerate(rows):
        for c, v in enumerate(row):
            if v is not None:
                win.doc.set_input(win.current_sheet, r0 + r, c0 + c, str(v))
    win.grid.refresh()


TABLE = [["Name", "Score"], ["b", 2], ["a", 3], ["c", 1], ["a", 3]]


def test_all_ribbon_tabs_present(win):
    titles = [b.text() for b in win.ribbon._group.buttons()]
    assert titles == ["Home", "Insert", "Page Layout", "Formulas", "Data", "Review", "View"]


def test_find_replace_dialog(win):
    fill(win, [["apple pie"], ["Apple"], ["banana"]])
    f = win.feat
    f.find_replace(False)
    dlg = f._find
    dlg.find_edit.setText("apple")
    dlg.find_all()
    assert dlg.results.topLevelItemCount() == 2
    win.grid.select_cell(0, 0)
    dlg.find_next()
    assert win.grid.sel.active == (1, 0)
    dlg.replace_edit.setText("pear")
    dlg.replace_all()
    s = win.current_sheet
    assert s.value(0, 0) == "pear pie" and s.value(1, 0) == "pear"
    win.doc.undo.undo()
    assert s.value(0, 0) == "apple pie"
    dlg.close()


def test_format_cells_dialog_applies_only_changes(win):
    from tabrix.ui.dialogs.format_cells import FormatCellsDialog, build_number_format
    assert build_number_format("Number", 1, True) == "#,##0.0"
    assert build_number_format("Currency", 2, symbol="€") == '"€"#,##0.00'
    assert build_number_format("Percentage", 0) == "0%"
    assert build_number_format("Scientific", 3) == "0.000E+00"
    fill(win, [["1234.5", "x"]])
    s = win.current_sheet
    win.doc.apply_style(s, [CellRange(0, 1, 0, 1)], italic=True)
    win.grid.select_range(CellRange(0, 0, 0, 1), (0, 0))
    dlg = FormatCellsDialog(win)
    dlg.cat_list.setCurrentRow(1)          # Number
    dlg.decimals.setValue(1)
    dlg.bold.setChecked(True)
    dlg._choose_border("outside", "Outline")
    assert dlg.changes() == {"bold": True, "number_format": "#,##0.0"}
    dlg.apply()
    assert s.get(0, 0).style.number_format == "#,##0.0" and s.get(0, 0).style.bold
    assert s.get(0, 1).style.italic and s.get(0, 1).style.bold      # italic kept
    assert s.get(0, 0).style.border_left is not None and s.get(0, 1).style.border_right is not None
    win.doc.undo.undo()
    assert s.get(0, 0).style.number_format == "General"


def test_custom_sort_dialog(win):
    from tabrix.ui.dialogs.data_dialogs import SortDialog
    fill(win, TABLE)
    s = win.current_sheet
    dlg = SortDialog(win, CellRange(0, 0, 4, 1), True)
    dlg.levels[0][1].setCurrentIndex(1)     # Score
    dlg.levels[0][2].setCurrentIndex(1)     # descending
    dlg.add_level()
    dlg.levels[1][1].setCurrentIndex(0)     # then Name ascending
    dlg.apply()
    assert [s.value(r, 0) for r in range(1, 5)] == ["a", "a", "b", "c"]
    assert s.value(0, 0) == "Name"


def test_filter_toggle_and_popup(win):
    from tabrix.ui.dialogs.data_dialogs import FilterPopup
    fill(win, TABLE)
    s = win.current_sheet
    win.grid.select_cell(1, 0)
    win.feat.filter.trigger()
    assert s.autofilter == CellRange(0, 0, 4, 1) and win.feat.filter.isChecked()
    pop = FilterPopup(win, 0)
    labels = [i.text() for i in pop.value_items()]
    assert labels == ["a", "b", "c"]
    pop.value_items()[0].setCheckState(Qt.Unchecked)   # hide "a"
    pop._ok()
    assert s.hidden_rows == {2, 4}
    win.feat.clear_filters()
    assert s.hidden_rows == set()
    win.feat.filter.trigger()
    assert s.autofilter is None


def test_remove_duplicates(win, monkeypatch):
    from tabrix.ui.dialogs import data_dialogs
    fill(win, TABLE)
    monkeypatch.setattr(data_dialogs.RemoveDuplicatesDialog, "exec", lambda self: QDialog.Accepted)
    win.grid.select_cell(1, 1)
    win.feat.remove_duplicates()
    s = win.current_sheet
    assert [s.value(r, 0) for r in range(1, 5)] == ["b", "a", "c", None]


def test_insert_function(win):
    from tabrix.ui.dialogs.data_dialogs import InsertFunctionDialog
    got = []
    dlg = InsertFunctionDialog(win, got.append)
    dlg.search.setText("vlookup")
    assert dlg.selected_name() == "VLOOKUP" and "VLOOKUP(" in dlg.signature.text()
    dlg._ok()
    assert got == ["VLOOKUP"]
    win.feat.insert_function_text("SUM")
    assert win.grid.editing and win.grid.editor.text() == "=SUM("
    win.grid.cancel_edit()


def test_insert_chart_and_layer(win):
    fill(win, [["Region", "Q1"], ["N", 5], ["S", 7]])
    win.grid.select_cell(1, 1)
    win.feat.charts["column"].trigger()
    s = win.current_sheet
    assert len(s.charts) == 1 and s.charts[0].source == CellRange(0, 0, 2, 1)
    item = win.chart_layer.items[s.charts[0].id]
    assert item.isVisible() and item.width() > 100
    img = item.grab()
    assert not img.isNull()
    item.setFocus()
    QTest.keyClick(item, Qt.Key_Delete)
    assert s.charts == [] and not win.chart_layer.items
    win.undo()
    assert len(s.charts) == 1 and len(win.chart_layer.items) == 1


def test_chart_painter_all_kinds(qapp):
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QImage, QPainter
    from tabrix.engine.chart import Chart, chart_data
    from tabrix.engine.document import Document
    from tabrix.ui.charts import nice_ticks, paint_chart
    from tabrix.ui.theme import DARK, LIGHT
    assert nice_ticks(0, 97) == [0, 20, 40, 60, 80, 100]
    assert nice_ticks(-3, 3)[0] <= -3 and nice_ticks(-3, 3)[-1] >= 3
    doc = Document()
    s = doc.wb.sheets[0]
    for r, row in enumerate([["k", "a", "b"], ["x", "1", "-2"], ["y", "3", "4"]]):
        for c, v in enumerate(row):
            doc.set_input(s, r, c, v)
    for kind in ("column", "bar", "line", "area", "pie", "scatter"):
        for theme in (LIGHT, DARK):
            ch = Chart(kind, CellRange(0, 0, 2, 2), title=kind)
            img = QImage(400, 260, QImage.Format_ARGB32)
            p = QPainter(img)
            paint_chart(p, QRect(0, 0, 400, 260), ch, chart_data(s, ch), theme)
            p.end()
    empty = Chart("column", CellRange(10, 10, 12, 12))
    img = QImage(200, 120, QImage.Format_ARGB32)
    p = QPainter(img)
    paint_chart(p, QRect(0, 0, 200, 120), empty, chart_data(s, empty), LIGHT)
    p.end()


def test_view_toggles_and_show_formulas(win):
    fill(win, [["2", "=A1*3"]])
    f = win.feat
    f.show_formulas.trigger()
    assert win.grid.show_formulas
    f.headings.trigger()
    assert win.grid.header_w == 0
    f.headings.trigger()
    f.gridlines.trigger()
    assert not win.current_sheet.show_gridlines
    win.undo()
    assert win.current_sheet.show_gridlines
    f.formula_bar.trigger()
    assert not win.formula_bar.isVisible()
    f.formula_bar.trigger()
    assert win.formula_bar.isVisible()
    f.zoom_100.trigger()
    assert win.grid.zoom == 1.0


def test_import_csv_into_new_sheet(win, tmp_path):
    p = tmp_path / "sales data.csv"
    p.write_text("a,b\n1,2\n", encoding="utf-8")
    win.feat.import_csv_path(p)
    assert win.current_sheet.name == "sales data" and win.current_sheet.value(1, 1) == 2
    win.undo()
    assert len(win.doc.wb.sheets) == 1


def test_notes_navigation(win):
    s = win.current_sheet
    win.doc.set_note(s, 3, 1, "one")
    win.doc.set_note(s, 7, 0, "two")
    win.grid.select_cell(0, 0)
    win.feat.next_note.trigger()
    assert win.grid.sel.active == (3, 1)
    win.feat.next_note.trigger()
    assert win.grid.sel.active == (7, 0)
    win.feat.prev_note.trigger()
    assert win.grid.sel.active == (3, 1)


# ---------------------------------------------------------------------------- settings and AI

def make_package(root, edition="lite", runtime="test-runtime"):
    root.mkdir(parents=True, exist_ok=True)
    payload = b"synthetic test payload"
    (root / "weights.bin").write_bytes(payload)
    (root / "tabrix-model.json").write_text(json.dumps({
        "format": "tabrix-model", "format_version": 1, "id": f"tabrix-{edition}", "name": f"TABRIX {edition.title()}",
        "edition": edition, "version": "1.0.0", "runtime": {"id": runtime},
        "files": [{"path": "weights.bin", "size": len(payload), "sha256": hashlib.sha256(payload).hexdigest()}],
    }))
    return root


def test_settings_dialog_pages_and_theme(win):
    from tabrix.ui.settings import SettingsDialog
    dlg = SettingsDialog(win.ctx, win, "Appearance")
    dlg.settingChanged.connect(win._on_setting_changed)
    assert dlg.nav.count() == 5 and dlg.stack.currentIndex() == 1
    dlg._set("appearance.theme", "dark")
    assert win.theme.dark
    dlg._set("spreadsheet.enter_moves", "right")
    assert win.grid.enter_moves == "right"
    dlg.close()


def test_ai_models_page_empty_state_and_import(win, tmp_path):
    from tabrix.ui.settings import SettingsDialog
    dlg = SettingsDialog(win.ctx, win, "AI Models")
    page = dlg.ai_page
    assert not page.banner.isHidden() and page.banner.text() == NO_MODEL_MESSAGE
    for ed in ("standard", "lite"):
        assert not any(page.manager.edition_dir(ed).iterdir())    # folders exist and are empty
        assert "No model installed" in page.cards[ed].combo.currentText()
    src = make_package(tmp_path / "download" / "pkg")
    model = page.import_path(src)
    assert model is not None and model.edition == "lite"
    assert page.banner.isHidden()
    card = page.cards["lite"]
    assert card.current().key == model.key and "TABRIX Lite" in card.combo.currentText()
    assert "not included in this build" in card.details.text()
    assert win.config.get("ai.selected.lite") == model.key
    card.remove()
    assert not page.banner.isHidden() and not any(page.manager.edition_dir("lite").iterdir())
    dlg.close()


def test_ai_models_page_change_directory(win, tmp_path):
    from tabrix.ui.settings import SettingsDialog
    dlg = SettingsDialog(win.ctx, win, "AI Models")
    page = dlg.ai_page
    other = tmp_path / "elsewhere"
    page._change_dir(str(other))
    assert (other / "standard").is_dir() and (other / "lite").is_dir()
    assert page.dir_edit.text() == str(other)
    page.reset_folder()
    assert win.config.get("ai.models_dir") is None
    dlg.close()


def test_ai_panel_without_model_never_answers(win):
    win.show_ai_panel(True)
    panel = win.ai_panel
    assert panel.state_label.text() == NO_MODEL_MESSAGE
    assert not panel.send_btn.isEnabled()
    assert win.status.ai.text() == "AI: No model"
    panel.input.setPlainText("What is the total?")
    panel.send()
    from tabrix.ui.ai_panel import Bubble
    assert win.assistant.history == []          # nothing was sent, nothing invented
    assert [b.text for b in panel.chat.findChildren(Bubble)] == [NO_MODEL_MESSAGE]
    win.show_ai_panel(False)


class _Loaded(LoadedModel):
    reply = "=SUM(A1:A2)\nAdds the two values."

    def generate(self, request, on_token, cancel):
        for part in self.reply.split(" "):
            on_token(part + " ")
        return GenerationResult(self.reply)

    def unload(self):
        pass


class _Backend(InferenceBackend):
    id = "test-runtime"
    display_name = "Test stub"
    version = "1.0"

    def load(self, model_dir, manifest, options):
        return _Loaded()


def _wait(cond, ms=5000):
    import time
    end = time.monotonic() + ms / 1000
    while not cond() and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    return cond()


def test_ai_panel_streams_reply_and_inserts_formula(win):
    from tabrix.ui.ai_panel import Bubble
    register_backend(_Backend)
    try:
        make_package(win.ctx.models.edition_dir("lite") / "pkg")
        win.ctx.models.scan()
        fill(win, [["4"], ["6"]])
        win.grid.select_cell(2, 0)
        win.show_ai_panel(True)
        panel = win.ai_panel
        panel.refresh_status()
        assert panel.send_btn.isEnabled() and panel.state_box.isHidden()
        panel.task_box.setCurrentIndex(1)       # Write a formula
        panel.input.setPlainText("add A1 and A2")
        panel.send()
        assert _wait(lambda: not panel._busy)
        assert [t.role for t in win.assistant.history] == ["user", "assistant"]
        bubbles = panel.chat.findChildren(Bubble)
        assert bubbles[-1].text.startswith("=SUM(A1:A2)")
        insert = [b for b in bubbles[-1].findChildren(type(panel.send_btn)) if b.text().startswith("Insert")]
        assert insert
        insert[0].click()
        assert win.current_sheet.get(2, 0).formula == "=SUM(A1:A2)" and win.current_sheet.value(2, 0) == 10
        assert win.status.ai.text().startswith("AI: Lite")
        panel.clear_conversation()
        assert win.assistant.history == [] and len(panel.past_sessions) == 1
    finally:
        win.assistant.unload()
        unregister_backend("test-runtime")


def test_ai_panel_action_confirmation(win):
    from tabrix.ui.ai_panel import Bubble
    register_backend(_Backend)
    old = _Loaded.reply
    _Loaded.reply = ('I will add a header.\n```tabrix-actions\n[{"action":"set_values","range":"B1",'
                     '"values":[["Total"]]}]\n```')
    try:
        make_package(win.ctx.models.edition_dir("lite") / "pkg")
        win.ctx.models.scan()
        win.show_ai_panel(True)
        panel = win.ai_panel
        panel.refresh_status()
        panel.task_box.setCurrentIndex(4)       # Do it for me
        panel.input.setPlainText("add a header")
        panel.send()
        assert _wait(lambda: not panel._busy)
        bubble = panel.chat.findChildren(Bubble)[-1]
        assert "tabrix-actions" not in bubble.text
        assert win.current_sheet.get(0, 1) is None          # nothing applied before confirmation
        apply_btn = [b for b in bubble.findChildren(type(panel.send_btn)) if b.text() == "Apply Changes"][0]
        apply_btn.click()
        assert win.current_sheet.value(0, 1) == "Total"
        win.undo()
        assert win.current_sheet.get(0, 1) is None
    finally:
        _Loaded.reply = old
        win.assistant.unload()
        unregister_backend("test-runtime")


def test_no_ambiguous_shortcuts(win):
    seen = {}
    for a in win.actions():
        for sc in a.shortcuts():
            key = sc.toString()
            assert key not in seen, f"{key} is used by both '{seen[key]}' and '{a.text()}'"
            seen[key] = a.text()
