"""Changing answers later, bad answers, layouts, exports, and reads while files are being saved."""
import importlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import granite, risk, store
from backend.export import safe_cell
from backend.formats import match_format

FIX = Path(__file__).resolve().parent.parent / "fixtures"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MOCK_GRANITE", "1")
    from backend import main
    importlib.reload(main)
    return TestClient(main.app)


def upload(client, name, content=None):
    return client.post("/api/files", files={"file": (name, content or (FIX / name).read_bytes())}).json()


def answers_for(result, **changes):
    out = []
    for q in result["questions"]:
        value = changes.get(q["kind"]) or q["preselected"] or "3"
        out.append({"question_id": q["question_id"], "value": value})
    return out


def save(client, result, columns=(), **changes):
    return client.post(f"/api/files/{result['file_id']}/answers",
                       json={"answers": answers_for(result, **changes), "columns": list(columns)})


def test_an_answer_that_was_not_offered_saves_nothing(client, tmp_path):
    first = upload(client, "shift1_log.csv")
    refused = save(client, first, duplicate="99")
    assert refused.status_code == 400 and "not one of the answers" in refused.json()["error"]["message"]
    assert not list((tmp_path / "formats").glob("*"))
    assert client.get(f"/api/files/{first['file_id']}/status").json()["status"] == "needs_check"


def test_two_columns_cannot_be_the_same_thing(client, tmp_path):
    first = upload(client, "shift1_log.csv")
    refused = save(client, first, columns=[{"position": 1, "field": "operator"}])
    assert refused.status_code == 400 and "can't both be the operator" in refused.json()["error"]["message"]
    assert not list((tmp_path / "formats").glob("*"))


def test_changing_an_answer_fixes_the_file_and_its_lookalikes(client, tmp_path):
    first = upload(client, "shift1_log.csv")
    save(client, first, unsure="extra")  # Ref is the lot number, so this is the wrong answer
    second = upload(client, "shift2_export.csv")
    assert second["recognized"]
    assert client.get("/api/records").json()["rows"][0]["lot"] is None

    again = client.get(f"/api/files/{first['file_id']}/questions").json()
    assert again["status"] == "ready"
    assert next(q for q in again["questions"] if q["kind"] == "unsure")["preselected"] == "extra"
    assert save(client, again, unsure="lot").status_code == 200

    found = client.post("/api/find", json={"text": "4417"}).json()
    assert {e["file_id"] for e in found["history"]["entries"]} == {second["file_id"]}
    assert client.get("/api/files").json()[0]["held"] == 1
    assert [p.name for p in (tmp_path / "formats").glob("fmt?.json")] == ["fmt1.json"]


def test_a_matched_column_can_be_corrected(client):
    first = upload(client, "shift1_log.csv")
    save(client, first)
    shift = next(m for m in first["matched"] if m["field"] == "shift")
    again = client.get(f"/api/files/{first['file_id']}/questions").json()
    save(client, again, columns=[{"position": shift["position"], "field": "extra"}])
    row = client.get("/api/records").json()["rows"][0]
    assert row["shift"] is None and shift["header"] in row["extra"]


def test_correcting_a_recognized_file_leaves_the_first_one_alone(client):
    first = upload(client, "shift1_log.csv")
    save(client, first)
    second = upload(client, "shift2_export.csv")
    step = next(m for m in second["matched"] if m["field"] == "step")
    saved = save(client, second, columns=[{"position": step["position"], "field": "extra"}]).json()
    assert saved["format_id"] == "fmt2"
    steps = {}
    for row in client.get("/api/records").json()["rows"]:
        steps.setdefault(row["file_id"], set()).add(row["step"])
    assert None not in steps[first["file_id"]] and steps[second["file_id"]] == {None}


def test_saving_a_recognized_file_unchanged_adds_no_layout(client, tmp_path):
    save(client, upload(client, "shift1_log.csv"))
    second = upload(client, "shift2_export.csv")
    assert save(client, second).json()["format_id"] == "fmt1"
    assert [p.name for p in (tmp_path / "formats").glob("fmt?.json")] == ["fmt1.json"]


def test_reads_never_fail_while_files_are_being_saved(client):
    first = upload(client, "shift1_log.csv")
    save(client, first)
    sheet = (FIX / "shift2_export.csv").read_bytes()
    paths = ["/api/files", "/api/records", "/api/held", "/api/timeline/4417", "/api/records.csv"]
    with ThreadPoolExecutor(12) as pool:
        sent = [pool.submit(upload, client, f"shift{n}.csv", sheet) for n in range(8)]
        read = [pool.submit(client.get, paths[n % len(paths)]) for n in range(60)]
        # The lot is in shift 2, so its timeline is a 404 until the first of those files is in.
        assert {r.result().status_code for r in read} <= {200, 404}
        ids = [s.result()["file_id"] for s in sent]
    assert len(set(ids)) == 8
    listed = [f for f in client.get("/api/files").json() if f["file_id"] in ids]
    assert {f["status"] for f in listed} == {"ready"} and len({f["entries"] for f in listed}) == 1


def layout(number, *headers):
    fields = ["lot", "time", "machine"]
    return {"format_id": f"fmt{number}", "headers": list(headers), "mapping": dict(zip(headers, fields))}


def test_the_closest_layout_wins_not_the_first():
    close, exact = layout(1, "Lot No", "Start Time", "Machine A"), layout(2, "Lot No", "Start Time", "Machine B")
    assert match_format(["Lot No", "Start Time", "Machine B"], [close, exact])["format_id"] == "fmt2"
    assert match_format(["Lot No", "Start Time", "Machine A"], [close, exact])["format_id"] == "fmt1"


def test_an_exact_column_name_is_not_taken_by_a_similar_one():
    saved = layout(1, "Lot", "Time 21", "Time 2")
    got = match_format(["Lot", "Time 2", "Time 21"], [saved])
    assert got["header_map"] == {"Lot": "Lot", "Time 2": "Time 2", "Time 21": "Time 21"}


def test_the_demo_reply_is_only_used_for_the_sample_lot(monkeypatch):
    monkeypatch.setenv("MOCK_GRANITE", "1")
    entry = {"lot": "9001", "machine": "Press 1", "time": "2021-06-01T08:00", "step": "Stamping"}
    reply = granite.draft_reply({}, {"lot": "9001", "part": "C-1", "entries": [entry]}, {"links": []})
    text = " ".join(s["text"] for s in reply["sections"])
    assert reply["source"] == "fallback" and "Press 1" in text and "4417" not in text


@pytest.mark.parametrize("cell, out", [("=1+1", "'=1+1"), ("@SUM(A1)", "'@SUM(A1)"), ("+cmd|x", "'+cmd|x"),
                                       ("-5", "-5"), ("+1,200.5", "+1,200.5"), ("-", "-"), ("Press 3", "Press 3"),
                                       ("", ""), (12, 12), (None, None)])
def test_cells_that_look_like_formulas_stay_text(cell, out):
    assert safe_cell(cell) == out


def test_nearby_records_give_the_same_links_as_all_records(tmp_path):
    con = store.connect(str(tmp_path / "t.db"))
    rows = [{"entry_id": f"f1-r{n}", "file_id": "f1", "source_file": "a.csv", "source_row": n, "lot": str(n % 40),
             "part": "B", "machine": f"Press {n % 3}", "alarm": f"A_{n % 5}", "operator": f"OP-{n % 4}",
             "shift": str(n % 2), "time": f"2021-{1 + n % 6:02d}-{1 + n % 28:02d}T{n % 24:02d}:15"}
            for n in range(400)]
    store.save_entries(con, rows)
    for lot in ("0", "7", "39"):
        for hours in (0.5, 4, 48):
            near = store.entries_around(con, lot, hours)
            assert risk.find_links(lot, near, hours) == risk.find_links(lot, store.all_entries(con), hours)


def test_search_finds_text_that_is_stored_escaped(tmp_path):
    con = store.connect(str(tmp_path / "t.db"))
    store.save_entries(con, [{"entry_id": "f1-r1", "lot": "1", "time": None, "source_file": "a", "source_row": 1,
                              "original_row": {"Note": 'Señal 3/4" roja'}}])
    from backend.pipeline import value_matches
    for text in ("señal", '3/4"', "ROJA"):
        assert value_matches(text, store.entries_with(con, text))["total"] == 1
