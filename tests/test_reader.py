from pathlib import Path

from backend import reader

FIX = Path(__file__).resolve().parents[1] / "fixtures"


def _read(name):
    return reader.read_table(str(FIX / name), name)


def test_shift1_header_row_and_skipped_rows():
    t = _read("shift1_log.csv")
    assert t["header_row"] == 4
    assert t["headers"][:3] == ["Ref", "Part", "Qty"]
    assert [s["source_row"] for s in t["skipped"]] == [1, 2, 3]
    assert [s["reason"] for s in t["skipped"]] == ["title", "title", "blank"]
    assert t["source_rows"][0] == 5
    assert len(t["rows"]) == len(t["source_rows"])


def test_shift2_header_row_and_skipped_rows():
    t = _read("shift2_export.csv")
    assert t["header_row"] == 3
    assert t["headers"][0] == "REF"
    assert [s["source_row"] for s in t["skipped"]] == [1, 2]
    assert t["source_rows"][0] == 4


def test_shift3_header_row_and_skipped_rows():
    t = _read("shift3.xlsx")
    assert t["header_row"] == 3
    assert t["headers"][0] == "Ref#"
    assert [s["source_row"] for s in t["skipped"]] == [1, 2]
    assert t["source_rows"][0] == 4


def test_no_blank_rows_in_rows():
    for name in ("shift1_log.csv", "shift2_export.csv", "shift3.xlsx"):
        t = _read(name)
        assert all(any(c.strip() for c in r) for r in t["rows"])


def test_empty_and_repeated_columns_do_not_crash(tmp_path):
    p = tmp_path / "x.csv"
    p.write_text("Ref,Gap,Same\n1,,x\n2,,x\n")
    t = reader.read_table(str(p), "x.csv")
    assert t["header_row"] == 1
    assert t["headers"] == ["Ref", "Gap", "Same"]
    assert t["rows"] == [["1", "", "x"], ["2", "", "x"]]


def _csv(tmp_path, text, encoding="utf-8"):
    p = tmp_path / "x.csv"
    p.write_bytes(text.encode(encoding))
    return reader.read_table(str(p), "x.csv")


def test_every_column_gets_its_own_name(tmp_path):
    t = _csv(tmp_path, "Lot,Note,,Note\nA1,hot,x,cold\n")
    assert t["headers"] == ["Lot", "Note", "Column 3", "Note (2)"]


def test_a_new_name_never_repeats_an_existing_one(tmp_path):
    t = _csv(tmp_path, "Note,Note,Note (2),Column 4,\na,b,c,d,e\n")
    assert len(set(t["headers"])) == 5
    assert t["headers"][2:4] == ["Note (2)", "Column 4"]


def test_cells_past_the_last_header_are_kept(tmp_path):
    t = _csv(tmp_path, "Lot,Qty,,\nA1,5,,\nA2,6,checked by QA\n")
    assert t["headers"] == ["Lot", "Qty", "Column 3"]
    assert t["rows"] == [["A1", "5", ""], ["A2", "6", "checked by QA"]]


def test_csv_saved_by_excel_on_windows(tmp_path):
    t = _csv(tmp_path, "Lot,Temp\nA1,20\u00b0C\n", "cp1252")
    assert t["rows"] == [["A1", "20\u00b0C"]]
