"""Filling in held rows, the sample files, and what is hidden from Granite."""
import importlib
import json

import pytest
from fastapi.testclient import TestClient

from backend import granite


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MOCK_GRANITE", "1")
    from backend import main
    importlib.reload(main)
    return TestClient(main.app)


@pytest.fixture
def loaded(client):
    assert client.get("/api/samples").json() == {"offered": True}
    assert "lot 4417" in client.post("/api/samples").json()["message"]
    return client


def view_row(client, file_id, row):
    rows = client.get(f"/api/files/{file_id}/view", params={"q": "", "kind": ""}).json()["rows"]
    return next(r for r in rows if r["source_row"] == row)


def held(client, reason):
    return next(h for h in client.get("/api/held").json() if h["reason"] == reason)


def test_the_samples_are_ready_to_search(loaded):
    files = loaded.get("/api/files").json()
    assert [f["status"] for f in files] == ["ready"] * 3
    found = loaded.post("/api/find", json={"text": "Burrs on lot 4417"}).json()
    assert found["history"]["part"] == "B-220" and len(found["links"]) == 8
    assert loaded.get("/api/samples").json() == {"offered": False}
    assert loaded.post("/api/samples").status_code == 409


def test_samples_are_not_offered_with_the_real_model(client, monkeypatch):
    monkeypatch.setenv("MOCK_GRANITE", "0")
    assert client.get("/api/samples").json() == {"offered": False}


def test_a_missing_lot_can_be_typed_and_taken_back(loaded):
    row = held(loaded, "no_lot")
    url = f"/api/files/{row['file_id']}/rows/{row['source_row']}"
    assert loaded.put(url, json={"value": "  "}).status_code == 400
    before = loaded.get("/api/records").json()["total"]
    assert loaded.put(url, json={"value": "9001"}).status_code == 200
    [entry] = loaded.post("/api/find", json={"text": "9001"}).json()["history"]["entries"]
    assert entry["typed"] == ["lot"] and entry["original_row"] == row["original_row"]
    assert loaded.get("/api/records").json()["total"] == before + 1
    assert loaded.put(url, json={"value": "9002"}).status_code == 404  # no longer held

    assert loaded.delete(url).status_code == 200
    assert held(loaded, "no_lot") == row
    assert loaded.get("/api/records").json()["total"] == before
    assert loaded.delete(url).status_code == 404


def test_a_typed_time_has_to_be_readable(loaded):
    row = held(loaded, "bad_time")
    url = f"/api/files/{row['file_id']}/rows/{row['source_row']}"
    refused = loaded.put(url, json={"value": "after lunch"})
    assert refused.status_code == 400 and "after lunch" in refused.json()["error"]["message"]
    loaded.put(url, json={"value": "5/4/21 4:15p"})
    shown = view_row(loaded, row["file_id"], row["source_row"])
    assert shown["typed"] == ["time"] and "2021-05-04T16:15" in shown["clean"]
    assert loaded.get(f"/api/files/{row['file_id']}/detail").json()["counters"]["rows_held"] == 0


def test_a_typed_value_survives_changing_the_answers(loaded):
    row = held(loaded, "no_lot")
    loaded.put(f"/api/files/{row['file_id']}/rows/{row['source_row']}", json={"value": "9001"})
    again = loaded.get(f"/api/files/{row['file_id']}/questions").json()
    answers = [{"question_id": q["question_id"], "value": q["preselected"]} for q in again["questions"]]
    assert loaded.post(f"/api/files/{row['file_id']}/answers", json={"answers": answers}).status_code == 200
    assert loaded.post("/api/find", json={"text": "9001"}).json()["history"]


@pytest.mark.parametrize("url", ["/api/files/f1/rows/x", "/api/files/f1/rows/99999", "/api/files/f9/rows/5"])
def test_unknown_rows_are_a_404(loaded, url):
    assert loaded.put(url, json={"value": "1"}).status_code == 404
    assert loaded.delete(url).status_code == 404


def test_people_are_hidden_from_granite():
    def sent(header, *samples):
        profile = {"position": 0, "header": header, "detected_type": "text", "samples": list(samples)}
        return json.loads(granite._label_user([profile]).split("\n")[1])["samples"]

    assert sent("Op", "OP-411", "OP-420") == ["AA-000"]
    assert sent("Employee Name", "Ana Ruiz", "José Li") == ["Aaa Aaaa", "Aaaa Aa"]
    assert sent("OperatorName", "Ana Ruiz") == sent("OPName", "Ana Ruiz") == ["Aaa Aaaa"]
    assert sent("Process Engineer Name", "Ana Ruiz") == sent("Checked By", "Ana Ruiz") == ["Aaa Aaaa"]
    assert sent("Notes", "ask Sam") == ["aaa Aaa"]
    assert sent("Mach", "Press 3") == ["Press 3"]
    assert sent("Shop", "East") == ["East"]


def test_a_people_column_labeled_as_a_step_is_not_sent_for_merging(monkeypatch):
    monkeypatch.setenv("MOCK_GRANITE", "0")
    asked = []
    monkeypatch.setattr(granite, "_ask", lambda job, file_id, system, user, *a, **k: asked.append(user))
    profiles = [{"position": 0, "header": "Op", "distinct": ["Ana Ruiz"]},
                {"position": 1, "header": "Machine Name", "distinct": ["Press 3", "P3"]}]
    labels = [{"position": 0, "field": "step"}, {"position": 1, "field": "machine"}]
    granite.propose_merges(profiles, labels, "f1")
    assert len(asked) == 1 and "Press 3" in asked[0]
