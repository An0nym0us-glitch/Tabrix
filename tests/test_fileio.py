import pytest

from tabrix.engine.address import CellRange
from tabrix.engine.document import Document
from tabrix.engine.formula.values import ERR_NA
from tabrix.engine.style import BorderSide
from tabrix.fileio.registry import FileFormatError, open_document, save_document


def _sample():
    doc = Document()
    s = doc.wb.sheets[0]
    doc.set_input(s, 0, 0, "Item")
    doc.set_input(s, 0, 1, "Price")
    doc.set_input(s, 1, 0, "Pen")
    doc.set_input(s, 1, 1, "$1.50")
    doc.set_input(s, 2, 0, "Book")
    doc.set_input(s, 2, 1, "12")
    doc.set_input(s, 3, 1, "=SUM(B2:B3)")
    doc.set_input(s, 4, 1, "2024-03-05")
    doc.set_input(s, 5, 1, "#N/A")
    doc.apply_style(s, [CellRange(0, 0, 0, 1)], bold=True, fill="#FFEE00", h_align="center")
    doc.apply_borders(s, CellRange(0, 0, 3, 1), "all", BorderSide("thin", "#333333"))
    doc.set_note(s, 1, 0, "A blue pen")
    doc.set_col_widths(s, [0], 120)
    doc.set_row_heights(s, [0], 30)
    data = doc.add_sheet("Data")
    doc.set_input(data, 0, 0, "=Sheet1!B4*2")
    return doc


def test_xlsx_roundtrip(tmp_path):
    doc = _sample()
    path = tmp_path / "book.xlsx"
    save_document(doc, path)
    assert not doc.modified
    again = open_document(path)
    s = again.wb.sheets[0]
    assert [sh.name for sh in again.wb.sheets] == ["Sheet1", "Data"]
    assert s.value(0, 0) == "Item" and s.value(1, 1) == 1.5
    assert s.get(1, 1).style.number_format == "$#,##0.00"
    assert s.get(3, 1).formula == "=SUM(B2:B3)" and s.value(3, 1) == 13.5
    assert s.value(4, 1) == 45356 and s.get(4, 1).style.number_format == "yyyy-mm-dd"
    assert s.value(5, 1) is ERR_NA
    st = s.get(0, 0).style
    assert st.bold and st.fill == "#FFEE00" and st.h_align == "center" and st.border_top.color == "#333333"
    assert s.get(1, 0).note == "A blue pen"
    assert abs(s.col_width(0) - 120) <= 1 and abs(s.row_height(0) - 30) <= 1
    assert again.wb.sheets[1].value(0, 0) == 27


def test_csv_roundtrip(tmp_path):
    p = tmp_path / "data.csv"
    p.write_text("name,amount,when\nA,\"1,200\",2024-01-02\nB,15%,x\n", encoding="utf-8")
    doc = open_document(p)
    s = doc.wb.sheets[0]
    assert s.value(1, 1) == 1200 and s.value(2, 1) == 0.15 and s.value(1, 2) == 45293
    out = tmp_path / "out.csv"
    warnings = save_document(doc, out)
    assert warnings
    assert out.read_text(encoding="utf-8-sig").splitlines()[1] == "A,\"1,200\",2024-01-02"


def test_open_errors(tmp_path):
    with pytest.raises(FileFormatError):
        open_document(tmp_path / "missing.xlsx")
    bad = tmp_path / "broken.xlsx"
    bad.write_bytes(b"not a zip")
    with pytest.raises(FileFormatError):
        open_document(bad)
    legacy = tmp_path / "old.xls"
    legacy.write_bytes(b"x")
    with pytest.raises(FileFormatError, match="97-2003"):
        open_document(legacy)
