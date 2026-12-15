import pytest

from tabrix.engine.address import CellRange
from tabrix.engine.document import Document, FormulaSyntaxError
from tabrix.engine.find import FindOptions, find_all
from tabrix.engine.refs import shift_rows, translate, rename_sheet
from tabrix.engine.sortfilter import SortKey


def test_translate_refs():
    assert translate("=A1+$B$2+B$3+$C4", 2, 1) == "=B3+$B$2+C$3+$C6"
    assert translate("=SUM(A1:B2)", 1, 0) == "=SUM(A2:B3)"
    assert translate("=A1", -1, 0) == "=#REF!"
    assert translate("=Data!A1 + 'My Sheet'!B2", 1, 0) == "=Data!A2 + 'My Sheet'!B3"
    assert translate('="A1"&A1', 1, 0) == '="A1"&A2'


def test_shift_rows_insert_delete():
    assert shift_rows("=A5+A1", "S", "S", 2, 3) == "=A8+A1"
    assert shift_rows("=SUM(A1:A10)", "S", "S", 2, 3) == "=SUM(A1:A13)"
    assert shift_rows("=SUM(A1:A10)", "S", "S", 2, -3) == "=SUM(A1:A7)"
    assert shift_rows("=A3", "S", "S", 2, -1) == "=#REF!"
    assert shift_rows("=Other!A5", "S", "S", 0, 2) == "=Other!A5"
    assert rename_sheet("=Data!A1+data!B1", "Data", "New Name") == "='New Name'!A1+'New Name'!B1"


def test_input_undo_redo():
    doc = Document()
    s = doc.wb.sheets[0]
    doc.set_input(s, 0, 0, "5")
    doc.set_input(s, 0, 1, "=A1*2")
    assert s.value(0, 1) == 10
    doc.set_input(s, 0, 0, "7")
    assert s.value(0, 1) == 14 and doc.modified
    doc.undo.undo()
    assert s.value(0, 0) == 5 and s.value(0, 1) == 10
    doc.undo.redo()
    assert s.value(0, 1) == 14
    with pytest.raises(FormulaSyntaxError):
        doc.set_input(s, 0, 2, "=SUM(1,")


def test_number_format_from_input_and_style_undo():
    doc = Document()
    s = doc.wb.sheets[0]
    doc.set_input(s, 0, 0, "12%")
    assert s.get(0, 0).style.number_format == "0%"
    doc.apply_style(s, [CellRange(0, 0, 1, 1)], bold=True)
    assert s.get(1, 1).style.bold
    doc.undo.undo()
    assert s.get(1, 1) is None and not s.get(0, 0).style.bold


def test_insert_delete_rows_rewrites_formulas():
    doc = Document()
    s = doc.wb.sheets[0]
    for i in range(3):
        doc.set_input(s, i, 0, str(i + 1))
    doc.set_input(s, 3, 0, "=SUM(A1:A3)")
    doc.insert_rows(s, 1, 2)
    assert s.get(5, 0).formula == "=SUM(A1:A5)" and s.value(5, 0) == 6
    doc.delete_rows(s, 0, 1)
    assert s.get(4, 0).formula == "=SUM(A1:A4)" and s.value(4, 0) == 5
    doc.undo.undo()
    doc.undo.undo()
    assert s.get(3, 0).formula == "=SUM(A1:A3)" and s.value(3, 0) == 6


def test_copy_paste_translates_and_cut_moves():
    doc = Document()
    s = doc.wb.sheets[0]
    doc.set_input(s, 0, 0, "1")
    doc.set_input(s, 1, 0, "2")
    doc.set_input(s, 0, 1, "=A1*10")
    clip = doc.copy(s, CellRange(0, 1, 0, 1))
    doc.paste(s, clip, 1, 1)
    assert s.get(1, 1).formula == "=A2*10" and s.value(1, 1) == 20
    clip = doc.copy(s, CellRange(0, 0, 0, 0), cut=True)
    doc.paste(s, clip, 5, 5)
    assert s.get(0, 0) is None and s.value(5, 5) == 1


def test_paste_text_from_other_apps():
    doc = Document()
    s = doc.wb.sheets[0]
    doc.paste_text(s, "a\tb\r\n1\t2,000\r\n", 0, 0)
    assert s.value(0, 1) == "b" and s.value(1, 1) == 2000


def test_sort_and_filter():
    doc = Document()
    s = doc.wb.sheets[0]
    rows = [("Name", "Score"), ("b", "3"), ("a", "1"), ("c", "2")]
    for r, (n, v) in enumerate(rows):
        doc.set_input(s, r, 0, n)
        doc.set_input(s, r, 1, v)
    doc.sort(s, CellRange(0, 0, 3, 1), [SortKey(1, ascending=False)], has_header=True)
    assert [s.value(r, 0) for r in range(4)] == ["Name", "b", "c", "a"]
    doc.set_autofilter(s, CellRange(0, 0, 3, 1))
    doc.apply_filter(s, 0, {"a", "c"})
    assert s.hidden_rows == {1}
    doc.clear_filters(s)
    assert not s.hidden_rows


def test_sheets_rename_and_delete():
    doc = Document()
    s1 = doc.wb.sheets[0]
    s2 = doc.add_sheet("Data")
    doc.set_input(s2, 0, 0, "4")
    doc.set_input(s1, 0, 0, "=Data!A1*2")
    doc.rename_sheet(s2, "My Data")
    assert s1.get(0, 0).formula == "='My Data'!A1*2" and s1.value(0, 0) == 8
    doc.remove_sheet(s2)
    assert s1.get(0, 0).formula == "=#REF!*2"
    doc.undo.undo()
    assert s1.get(0, 0).formula == "='My Data'!A1*2" and s1.value(0, 0) == 8


def test_find_replace():
    doc = Document()
    s = doc.wb.sheets[0]
    doc.set_input(s, 0, 0, "apple pie")
    doc.set_input(s, 1, 0, "Apple")
    doc.set_input(s, 2, 0, "banana")
    assert find_all(s, FindOptions("apple")) == [(0, 0), (1, 0)]
    assert find_all(s, FindOptions("apple", match_case=True)) == [(0, 0)]
    assert find_all(s, FindOptions("apple", whole_cell=True)) == [(1, 0)]
    assert doc.replace_all(s, FindOptions("a*e"), "X") == 2
    assert s.value(1, 0) == "X"


def test_fill_down_and_remove_duplicates():
    doc = Document()
    s = doc.wb.sheets[0]
    doc.set_input(s, 0, 0, "1")
    doc.set_input(s, 0, 1, "=A1+1")
    doc.fill(s, CellRange(0, 1, 3, 1), "down")
    assert s.get(3, 1).formula == "=A4+1"
    for r, v in enumerate(["x", "y", "x", "z", "y"]):
        doc.set_input(s, r, 3, v)
    assert doc.remove_duplicates(s, CellRange(0, 3, 4, 3), [3], False) == 2
    assert [s.value(r, 3) for r in range(5)] == ["x", "y", "z", None, None]


def test_autofill_series_pattern_and_formulas():
    doc = Document()
    s = doc.wb.sheets[0]
    doc.set_input(s, 0, 0, "1")
    doc.set_input(s, 1, 0, "3")
    doc.set_input(s, 0, 1, "x")
    doc.set_input(s, 1, 1, "y")
    doc.set_input(s, 0, 2, "=A1*2")
    doc.set_input(s, 1, 2, "=A2*2")
    doc.autofill(s, CellRange(0, 0, 1, 2), CellRange(0, 0, 4, 2))
    assert [s.value(r, 0) for r in range(5)] == [1, 3, 5, 7, 9]
    assert [s.value(r, 1) for r in range(5)] == ["x", "y", "x", "y", "x"]
    assert s.get(4, 2).formula == "=A5*2" and s.value(4, 2) == 18
    doc.set_input(s, 0, 5, "Q")
    doc.autofill(s, CellRange(0, 5, 0, 5), CellRange(0, 5, 0, 7))
    assert s.value(0, 7) == "Q"
