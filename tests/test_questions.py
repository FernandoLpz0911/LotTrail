import pytest

from backend import granite, store
from backend.questions import read_question
from backend.records import query_records
from tests.test_records import entry, lots

OPTIONS = {"machine": ["Press 1", "Press 12", "Press 3"], "shift": ["1st", "2nd"], "stop": ["A_007", "A_101"],
           "date_min": "2021-05-03", "date_max": "2021-05-09"}


def read(question, options=OPTIONS):
    return {k: v for k, v in read_question(question, options).items() if v}


@pytest.mark.parametrize("question, filters", [
    ("Press 3 stops last week", {"machine": "Press 3", "stop": "any", "date_from": "2021-05-03", "date_to": "2021-05-09"}),
    ("what ran on press 12 yesterday?", {"machine": "Press 12", "date_from": "2021-05-08", "date_to": "2021-05-08"}),
    ("stop 101 on 2nd shift", {"stop": "A_101", "shift": "2nd"}),
    ("code 7", {"stop": "A_007"}),
    ("Press 1 since May 4", {"machine": "Press 1", "date_from": "2021-05-04"}),
    ("between May 4 and May 6th, 2021", {"date_from": "2021-05-04", "date_to": "2021-05-06"}),
    ("before 2021-05-05", {"date_to": "2021-05-05"}),
    ("who made lot 4417", {"q": "4417"}),
    ("part B-220 on Press 3", {"q": "B-220", "machine": "Press 3"}),
    ("Press 3 shift 2 stops", {"machine": "Press 3", "shift": "2nd", "stop": "any"}),
    ("stops on shift 1", {"shift": "1st", "stop": "any"}),
    ("lots from Press 3 on May 4", {"machine": "Press 3", "date_from": "2021-05-04", "date_to": "2021-05-04"}),
    ("stops by operator on May 4", {"stop": "any", "date_from": "2021-05-04", "date_to": "2021-05-04"}),
    ("stops since Tuesday May 4", {"stop": "any", "date_from": "2021-05-04"}),
    ("Press 9", {}),
    ("on Feb 31", {}),
    ("how are you", {}),
])
def test_rules(question, filters):
    assert read(question) == filters


def test_the_machine_number_is_not_the_shift():
    shifts = dict(OPTIONS, shift=["1", "2", "3"])
    assert read("Press 3 shift 2", shifts) == {"machine": "Press 3", "shift": "2"}
    assert read("machine 1 shift 1", dict(shifts, machine=["1", "2"])) == {"machine": "1", "shift": "1"}
    assert read("Press 3 3rd shift", shifts) == {"machine": "Press 3", "shift": "3"}


def test_no_records_yet():
    assert read("Press 3 last week", {"machine": [], "shift": [], "stop": [], "date_min": None, "date_max": None}) == {}


def test_any_stop_filter(tmp_path):
    con = store.connect(str(tmp_path / "t.db"))
    store.save_entries(con, [entry(1, "4417", "2021-05-04T16:15", alarm="A_101"),
                             entry(2, "4418", "2021-05-04T17:15"), entry(3, "4419", "2021-05-04T18:15", alarm="")])
    assert lots(query_records(con, {"stop": "any"}, 1)) == ["4417"]


def test_granite_cannot_add_values_that_are_not_there(monkeypatch):
    monkeypatch.setenv("MOCK_GRANITE", "0")
    monkeypatch.setattr(granite, "_ask", lambda *a, **k: {
        "q": "9999", "machine": "Press 9", "shift": "2nd", "stop": "A_101", "date_from": "last week", "date_to": None})
    got = granite.ask_records("stop 101 on 2nd shift", OPTIONS)
    assert got["source"] == "granite" and got["found"]
    assert {k: v for k, v in got["filters"].items() if v} == {"shift": "2nd", "stop": "A_101"}


def test_rules_take_over_when_granite_fails(monkeypatch):
    monkeypatch.setenv("MOCK_GRANITE", "0")
    monkeypatch.setattr(granite, "_ask", lambda *a, **k: None)
    got = granite.ask_records("Press 3", OPTIONS)
    assert got["source"] == "rules" and got["filters"]["machine"] == "Press 3"
