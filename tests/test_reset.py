"""Clearing a public demo: what goes, what stays, and when it runs."""
import importlib
import time

import pytest
from fastapi.testclient import TestClient

from backend import pipeline, store
from backend.pipeline import core


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MOCK_GRANITE", "1")
    monkeypatch.delenv("DEMO_RESET_HOURS", raising=False)
    from backend import main
    importlib.reload(main)
    return TestClient(main.app)


def wait_until(check):
    end = time.time() + 5
    while not check():
        assert time.time() < end, "timed out"
        time.sleep(0.02)


def test_clearing_leaves_an_empty_app_that_works_again(client, tmp_path):
    client.post("/api/samples")
    client.put("/api/settings", json={"window_hours": 9})
    client.put("/api/files/f2/rows/40", json={"value": "x"})
    pipeline.clear_all()

    assert client.get("/api/files").json() == []
    assert client.get("/api/records").json()["total"] == 0
    assert client.get("/api/held").json() == []
    assert client.get("/api/settings").json()["window_hours"] == 4
    left = [p.name for p in tmp_path.rglob("*") if p.is_file() and not p.name.startswith("wrapper.db")]
    assert left == ["last_id.json"]
    for table in ("entries", "held", "exchanges", "counters", "corrections"):
        assert store.connect(tmp_path / "wrapper.db").execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)
    assert "lot 4417" in client.post("/api/samples").json()["message"]
    assert [r["file_id"] for r in client.get("/api/files").json()] == ["f4", "f5", "f6"]


def test_a_file_still_being_read_keeps_its_layout(client):
    client.post("/api/samples")
    core._save({**core._load("f2"), "status": "working"})
    pipeline.clear_all()
    assert [r["file_id"] for r in client.get("/api/files").json()] == ["f2"]
    assert client.get("/api/files/f2/view").status_code == 200


def test_the_server_clears_at_the_start_and_again_after_the_wait(client, monkeypatch):
    client.post("/api/samples")
    core._save({**core._load("f2"), "status": "working"})  # the server stopped while reading it
    monkeypatch.setenv("DEMO_RESET_HOURS", str(1 / 3600))
    with client:
        assert client.get("/api/files").json() == []
        client.post("/api/samples")
        wait_until(lambda: client.get("/api/files").json() == [])


def test_a_failed_clear_is_tried_again(client, monkeypatch):
    calls = []

    def fail_once(starting=False):
        calls.append(starting)
        if len(calls) == 2:
            raise OSError("disk full")

    monkeypatch.setattr(pipeline, "clear_all", fail_once)
    monkeypatch.setenv("DEMO_RESET_HOURS", "0.00001")
    with client:
        wait_until(lambda: len(calls) > 2)


def test_nothing_is_cleared_unless_asked(client):
    client.post("/api/samples")
    with client:
        time.sleep(0.2)
        assert len(client.get("/api/files").json()) == 3
        assert client.get("/api/demo").json() == {"saved_answers": True, "resets": False}
