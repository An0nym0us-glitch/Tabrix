"""Chart model, chart data interpretation, undo and XLSX round-trip."""
from tabrix.engine.address import CellRange, parse_range
from tabrix.engine.chart import Chart, chart_data, chart_layout
from tabrix.engine.document import Document
from tabrix.fileio.xlsx_io import read_xlsx, write_xlsx


def sample():
    doc = Document()
    s = doc.wb.sheets[0]
    for r, row in enumerate([["Region", "Q1", "Q2"], ["N", 1, 2], ["S", 3, 4], ["E", 5, None]]):
        for c, v in enumerate(row):
            if v is not None:
                doc.set_input(s, r, c, str(v))
    return doc, s


def test_chart_data_headers_and_labels():
    doc, s = sample()
    ch = Chart("column", parse_range("A1:C4"))
    assert chart_layout(s, ch) == (True, True)
    d = chart_data(s, ch)
    assert d.categories == ["N", "S", "E"]
    assert [x.name for x in d.series] == ["Q1", "Q2"]
    assert d.series[1].values == [2.0, 4.0, None]


def test_chart_data_switch_row_column_and_plain_numbers():
    doc, s = sample()
    d = chart_data(s, Chart("line", parse_range("A1:C4"), series_in_rows=True))
    assert d.categories == ["Q1", "Q2"] and [x.name for x in d.series] == ["N", "S", "E"]
    d = chart_data(s, Chart("line", parse_range("B2:B4")))
    assert d.categories == ["1", "2", "3"] and d.series[0].values == [1.0, 3.0, 5.0]


def test_scatter_uses_numeric_x():
    doc = Document()
    s = doc.wb.sheets[0]
    for r, (x, y) in enumerate([(1, 10), (2, 20), (4, 15)]):
        doc.set_input(s, r, 0, str(x))
        doc.set_input(s, r, 1, str(y))
    d = chart_data(s, Chart("scatter", parse_range("A1:B3")))
    assert d.x_values == [1.0, 2.0, 4.0] and d.series[0].values == [10.0, 20.0, 15.0]


def test_chart_undo_and_row_shift():
    doc, s = sample()
    ch = doc.add_chart(s, Chart("column", parse_range("A1:C4"), anchor=(6, 1)))
    assert s.charts == [ch]
    doc.update_chart(s, ch.id, "Move", anchor=(10, 2))
    assert s.charts[0].anchor == (10, 2)
    doc.insert_rows(s, 0, 2)
    assert s.charts[0].source == CellRange(2, 0, 5, 2) and s.charts[0].anchor == (12, 2)
    doc.undo.undo()
    assert s.charts[0].source == CellRange(0, 0, 3, 2)
    doc.remove_chart(s, ch.id)
    assert s.charts == []
    doc.undo.undo()
    assert len(s.charts) == 1
    doc.undo.undo()
    doc.undo.undo()
    assert s.charts == []


def test_deleting_chart_data_removes_chart():
    doc, s = sample()
    doc.add_chart(s, Chart("pie", parse_range("B2:B3")))
    doc.delete_rows(s, 1, 2)
    assert s.charts == []


def test_duplicate_sheet_copies_charts():
    doc, s = sample()
    doc.add_chart(s, Chart("bar", parse_range("A1:C4")))
    new = doc.duplicate_sheet(s)
    assert len(new.charts) == 1 and new.charts[0].id != s.charts[0].id


def test_xlsx_round_trip_all_types(tmp_path):
    doc, s = sample()
    for i, kind in enumerate(["column", "bar", "line", "area", "pie", "scatter"]):
        doc.add_chart(s, Chart(kind, parse_range("A1:C4"), title=kind.title(), anchor=(6 + i * 15, 4),
                               width=400, height=240, show_legend=kind != "pie"))
    s.charts.append(Chart("line", parse_range("A1:C4"), series_in_rows=True, anchor=(100, 0)))
    path = tmp_path / "charts.xlsx"
    write_xlsx(doc.wb, path)
    wb2, warnings = read_xlsx(path)
    assert warnings == []
    got = wb2.sheets[0].charts
    assert [c.kind for c in got] == ["column", "bar", "line", "area", "pie", "scatter", "line"]
    for a, b in zip(s.charts, got):
        assert (b.source, b.title, b.anchor, b.series_in_rows) == (a.source, a.title, a.anchor, a.series_in_rows)
        assert abs(b.width - a.width) <= 2 and abs(b.height - a.height) <= 2
    assert got[4].show_legend is False
