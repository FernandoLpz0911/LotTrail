"""Glue used by main.py: upload, check answers, build, store, find, draft.

Each uploaded file keeps a small JSON record in DATA_DIR/files/<file_id>.json
with what the routes need to answer later (questions, labels, steps,
counters). Entries, held rows, Granite exchanges and counters live in SQLite.
"""
import json
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path

from rapidfuzz import process as fuzz_process

from backend import build, export, fileview, formats, granite, progress, reader, records, review, risk, store, types

STEP_TITLES = {"header": "Found the header", "granite": "Asked IBM Granite",
               "cleaning": "Cleaned the values", "records": "Built the records"}
WORKING = {"header": "Finding the header...", "granite": "Asking IBM Granite what the columns mean...",
           "cleaning": "Cleaning the values...", "records": "Building the records..."}
KNOWN_FIELDS = ("machine", "step", "part")
DEFAULT_SETTINGS = {"window_hours": 4, "hand_time_minutes": None}


class UserError(Exception):
    """An error the person can fix. Shown as {"error": {"message", "fix"}}."""

    def __init__(self, message, fix, status=400):
        super().__init__(message)
        self.message, self.fix, self.status = message, fix, status


# Paths and small state

def data_dir():
    d = Path(os.environ.get("DATA_DIR", "data"))
    for sub in ("formats", "uploads", "files"):
        (d / sub).mkdir(parents=True, exist_ok=True)
    return d


_local = threading.local()
_lock = threading.RLock()  # one change to the saved files and layouts at a time


def con():
    """This thread's own connection. Sharing one let a read land in the middle of someone else's save."""
    path = str(data_dir() / "wrapper.db")
    if getattr(_local, "path", None) != path:
        _local.con, _local.path = store.connect(path), path
    return _local.con


def _record_path(file_id):
    return data_dir() / "files" / f"{file_id}.json"


def _load(file_id):
    p = _record_path(file_id)
    if not re.fullmatch(r"f\d+", file_id) or not p.exists():
        raise UserError("That file was not found.", "Go back to Files and pick it again.", 404)
    return json.loads(p.read_text())


def _save(rec):
    _write(_record_path(rec["file_id"]), rec)


def _write(path, data):
    """Write to the side and swap it in, so nobody reads half a file."""
    new = path.with_name(path.name + ".new")
    new.write_text(json.dumps(data))
    new.replace(path)


def delete_file(file_id):
    """Remove one file and everything saved from it. Saved layouts stay, so its look-alikes stay automatic."""
    with _lock:
        rec = _load(file_id)
        store.delete_file(con(), file_id)
        upload = Path(rec.get("path") or "")
        if upload.is_file() and upload.parent == data_dir() / "uploads":
            upload.unlink()
        _record_path(file_id).unlink()
    return {"deleted": file_id}


def _all_records():
    recs = []
    for p in (data_dir() / "files").glob("f*.json"):
        try:
            recs.append(json.loads(p.read_text()))
        except FileNotFoundError:
            pass  # removed while the list was being read
    return sorted(recs, key=lambda r: int(r["file_id"][1:]))


def _next_file_id():
    nums = [int(p.stem[1:]) for p in (data_dir() / "files").glob("f*.json")]
    return f"f{max(nums, default=0) + 1}"


def _now():
    return datetime.now().strftime("%Y-%m-%dT%H:%M")


# Upload

def save_upload(filename, content):
    name = Path(filename or "").name
    if not name.lower().endswith((".csv", ".xlsx", ".xls")):
        raise UserError("This file type can't be read.", "Save it as CSV or Excel (.xlsx) and drop it again.")
    if not content:
        raise UserError("This file is empty.", "Check that the file has rows, then drop it again.")
    file_id = _next_file_id()
    path = data_dir() / "uploads" / f"{file_id}_{name}"
    path.write_bytes(content)
    rec = {"file_id": file_id, "source_file": name, "path": str(path), "status": "working",
           "step": "header", "recognized": False, "format_id": None, "error": None,
           "timings": {"header": 0, "granite": 0, "cleaning": 0, "records": 0}, "started": time.time()}
    _save(rec)
    progress.set_step(file_id, "header")
    return rec


def read_upload(filename, content):
    """Save and read one upload. Numbering is one at a time, so two files never get the same ID."""
    with _lock:
        rec = save_upload(filename, content)
    return process(rec)


def process(rec):
    """Steps 1 to 5 (new layout) or 1, 2, 7, 8 (recognized). Returns a FileResult."""
    file_id = rec["file_id"]
    try:
        t0 = time.time()
        table = reader.read_table(rec["path"], rec["source_file"])
        if not table["headers"] or not table["rows"]:
            raise UserError("No rows were found in this file.",
                            "Check that the file has a header row and data under it.")
        profiles = types.profile_columns(table["headers"], table["rows"])
        rec["timings"]["header"] = round(time.time() - t0, 2)
        rec["data_rows"] = len(table["rows"])

        match = formats.match_format(table["headers"], formats.load_formats(str(data_dir() / "formats")))
        if match["matched"]:
            return _recognized(rec, table, match)

        _set_step(rec, "granite")
        t0 = time.time()
        log = []
        labels, fb1 = granite.label_columns(profiles, file_id, log=log)
        merges, fb2 = granite.propose_merges(profiles, labels, file_id, log=log)
        _save_exchanges(log)
        rec["timings"]["granite"] = round(time.time() - t0, 2)
        fell_back = fb1 or fb2
        if fb1:
            merges = []
        checked = review.build_questions(profiles, labels, merges, fb1)
        rec.update({"status": "needs_check", "step": "done", "profiles": profiles, "labels": labels,
                    "merges": merges, "questions": checked["questions"], "matched": checked["matched"],
                    "fell_back": fell_back, "new_columns": [], "granite_used": True})
        progress.set_step(file_id, "done")
        _save(rec)
        return file_result(rec)
    except UserError as e:
        _fail(rec, e.message, e.fix)
        raise
    except Exception as e:  # never leave a file stuck in "working"
        _fail(rec, "This file could not be read.", "Check that it opens in Excel, then drop it again.")
        raise UserError("This file could not be read.", "Check that it opens in Excel, then drop it again.") from e


def _set_step(rec, step):
    rec["step"] = step
    progress.set_step(rec["file_id"], step)
    _save(rec)


def _fail(rec, message, fix):
    rec.update({"status": "error", "step": "done", "error": {"message": message, "fix": fix}})
    _save(rec)


def _save_exchanges(log):
    for ex in log:
        ex["exchange_id"] = f"g{int(time.time() * 1000)}{ex['exchange_id']}"
        store.save_exchange(con(), ex)


def _recognized(rec, table, match):
    fmt = next(f for f in formats.load_formats(str(data_dir() / "formats")) if f["format_id"] == match["format_id"])
    mapping = {h: fmt["mapping"].get(match["header_map"].get(h), "extra") for h in table["headers"]}
    rec.update({"recognized": True, "format_id": fmt["format_id"], "new_columns": match["new_columns"],
                "questions": [], "fell_back": False, "granite_used": False,
                "matched": [{"position": i, "header": h, "field": mapping[h], "decided_by": "format"}
                            for i, h in enumerate(table["headers"])]})
    _build_and_store(rec, table, dict(fmt, headers=table["headers"], mapping=mapping), columns_right=None)
    return file_result(rec)


# Answers

def _field_of_question(q, labels_by_pos):
    if q["kind"] == "missing":
        return "lot" if "lot" in q["title"].lower() else "time"
    return labels_by_pos.get(q["positions"][0])


def file_questions(file_id):
    """What Check shows. After a file is saved it carries the earlier answers, so they can be changed."""
    rec = _load(file_id)
    if rec["status"] not in ("needs_check", "ready"):
        raise UserError("This file has nothing to check.", "Go back to Files.")
    earlier = rec.get("answers") or {}
    questions = [dict(q, preselected=earlier.get(q["question_id"], q["preselected"]))
                 for q in rec.get("questions", [])]
    return dict(file_result(rec), questions=questions)


def _moved_columns(rec, columns):
    """The matched columns, with the ones the person corrected."""
    matched = [dict(m) for m in rec["matched"]]
    by_position = {m["position"]: m for m in matched}
    for c in columns or []:
        m = by_position.get(c.get("position"))
        if m is None or c.get("field") not in granite.FIELDS:
            raise UserError("One of the column choices is not on the list.", "Pick again, then press Save.")
        if m["field"] != c["field"]:
            m.update(field=c["field"], decided_by="person")
    return matched


def apply_answers(file_id, answers, columns=None):
    with _lock:
        rec = _load(file_id)
        if rec["status"] not in ("needs_check", "ready"):
            raise UserError("This file has no questions waiting.", "Go back to Files.")
        if rec.get("recognized"):
            return _correct_recognized(rec, columns)
        return _save_answers(rec, answers, columns)


def _saved(rec):
    return {"file_id": rec["file_id"], "format_id": rec["format_id"], "entries": rec["entries"],
            "held": rec["held"], "data_rows": rec["data_rows"], "status": "ready"}


def _correct_recognized(rec, columns):
    """A look-alike file whose columns were wrong gets a layout of its own."""
    matched = _moved_columns(rec, columns)
    mapping = _one_column_per_field({m["header"]: m["field"] for m in matched})
    old = next((f for f in formats.load_formats(str(data_dir() / "formats"))
                if f["format_id"] == rec["format_id"]), {})
    fmt = {"name": rec["source_file"], "headers": [m["header"] for m in matched], "mapping": mapping,
           "value_rules": old.get("value_rules", {}), "created_at": _now()}
    table = reader.read_table(rec["path"], rec["source_file"])
    built = _built(table, fmt, rec["file_id"])
    rec["format_id"] = formats.save_format(fmt, str(data_dir() / "formats"))["format_id"]
    rec.update(matched=matched, started=time.time())
    _build_and_store(rec, table, fmt, columns_right=None, built=built)
    _save_known(rec["format_id"], rec["file_id"])
    return _saved(rec)


def _save_answers(rec, answers, columns):
    file_id = rec["file_id"]
    given = {a.get("question_id"): a.get("value") for a in answers}
    matched = _moved_columns(rec, columns)
    headers = [p["header"] for p in rec["profiles"]]
    labels_by_pos = {lb["position"]: lb.get("field") for lb in rec["labels"]}
    mapping = {headers[m["position"]]: m["field"] for m in matched}
    rules = {}
    for q in rec["questions"]:
        value = given.get(q["question_id"])
        if value is None:
            raise UserError("Some questions have no answer yet.", "Answer every question, then press Save.")
        if value not in [c["value"] for c in q["choices"]]:
            raise UserError(f'"{value}" is not one of the answers to "{q["title"]}"',
                            "Pick one of the answers shown, then press Save.")
        field = _field_of_question(q, labels_by_pos)
        if q["kind"] in ("unsure", "type_conflict"):
            mapping[headers[q["positions"][0]]] = value
        elif q["kind"] == "duplicate":
            for pos in q["positions"]:
                mapping[headers[pos]] = field if str(pos) == str(value) else "extra"
        elif q["kind"] == "missing":
            if value != "none":
                mapping[headers[int(value)]] = field
        elif q["kind"] == "merge":
            mapping.setdefault(headers[q["positions"][0]], field or "extra")
            if value == "yes":
                merge = next((m for m in rec["merges"] if m["position"] == q["positions"][0]), None)
                if merge and field:
                    rules.setdefault(field, {}).update({v: merge["name"] for v in merge["values"] if v != merge["name"]})
    for h in headers:
        mapping.setdefault(h, "extra")
    fmt = {"name": rec["source_file"], "headers": headers, "mapping": _one_column_per_field(mapping),
           "value_rules": rules, "created_at": _now()}
    if rec.get("format_id"):
        fmt["format_id"] = rec["format_id"]  # a correction replaces the layout saved the first time
    right = sum(1 for i, h in enumerate(headers) if labels_by_pos.get(i) == mapping[h])
    # Build first. If the file can't be read with these answers, no layout is saved.
    table = reader.read_table(rec["path"], rec["source_file"])
    built = _built(table, fmt, file_id)
    corrected = rec["status"] == "ready"
    if corrected:
        rec["started"] = time.time()
    fmt = formats.save_format(fmt, str(data_dir() / "formats"))
    rec.update(format_id=fmt["format_id"], matched=matched, answers=given, checked=len(rec["questions"]))
    _build_and_store(rec, table, fmt, columns_right=right, built=built)
    _save_known(fmt["format_id"], file_id)
    if corrected:
        _rebuild_lookalikes(fmt)
    return _saved(rec)


def _rebuild_lookalikes(fmt):
    """Files read with a layout that was just corrected are read again."""
    for rec in _all_records():
        if rec.get("recognized") and rec.get("format_id") == fmt["format_id"] and rec["status"] == "ready":
            table = reader.read_table(rec["path"], rec["source_file"])
            match = formats.match_format(table["headers"], [fmt])
            if match["matched"]:
                rec["started"] = time.time()
                _recognized(rec, table, match)


def _one_column_per_field(mapping):
    by_field = {}
    for header, field in mapping.items():
        if field != "extra" and field in by_field:
            raise UserError(f'"{by_field[field]}" and "{header}" can\'t both be the {export.SHOWN[field].lower()}.',
                            "Change one of them to Extra detail, then press Save.")
        by_field[field] = header
    return mapping


# Build, store, counters

def _known_path(format_id):
    return data_dir() / "formats" / f"{format_id}.known.json"


def _save_known(format_id, file_id):
    entries = store.file_entries(con(), file_id)
    _write(_known_path(format_id), {f: sorted({e[f] for e in entries if e.get(f)}) for f in KNOWN_FIELDS})


def _unseen(rec, entries):
    p = _known_path(rec["format_id"])
    if not rec.get("recognized") or not p.exists():
        return []
    known = json.loads(p.read_text())
    counts = {}
    for e in entries:
        for f in KNOWN_FIELDS:
            v = e.get(f)
            if v and v not in known.get(f, []):
                counts[(f, v)] = counts.get((f, v), 0) + 1
    return [{"field": f, "value": v, "count": n} for (f, v), n in counts.items()]


def _built(table, fmt, file_id):
    return build.build_entries(table, fmt, file_id, store.corrections(con(), file_id))


def _build_and_store(rec, table, fmt, columns_right, built=None):
    file_id = rec["file_id"]
    _set_step(rec, "cleaning")
    t0 = time.time()
    built = built or _built(table, fmt, file_id)
    rec["timings"]["cleaning"] = round(time.time() - t0, 2)
    _set_step(rec, "records")
    t0 = time.time()
    store.replace_file(con(), file_id, built["entries"], built["held"])
    rec["timings"]["records"] = round(time.time() - t0, 2)

    exchanges = store.exchanges(con(), file_id)
    tin = sum(x.get("tokens_in", 0) for x in exchanges)
    tout = sum(x.get("tokens_out", 0) for x in exchanges)
    counters = {
        "granite_calls": len(exchanges), "files_total": len(_all_records()),
        "files_with_granite": sum(1 for r in _all_records() if r.get("granite_used")),
        "seconds_to_records": round(time.time() - rec["started"], 1),
        "columns_right": columns_right, "columns_total": len(table["headers"]),
        "values_cleaned": built["values_cleaned"], "unseen_values": _unseen(rec, built["entries"]),
        "rows_held": len(built["held"]), "entries": len(built["entries"]), "data_rows": len(table["rows"]),
        "tokens_in": tin, "tokens_out": tout, "cost_usd": granite.cost(tin, tout)}
    store.save_counters(con(), file_id, counters)
    rec.update({"status": "ready", "step": "done", "entries": len(built["entries"]),
                "held": len(built["held"]), "data_rows": len(table["rows"])})
    progress.set_step(file_id, "done")
    _save(rec)


# Rows a person fills in


def _row_number(source_row):
    try:
        return int(source_row)
    except (TypeError, ValueError):
        return None


def fix_row(file_id, source_row, value):
    """Fill in the one cell that holds a row back. The file itself is not changed."""
    value = (value or "").strip() if isinstance(value, str) else ""
    with _lock:
        row = _row_number(source_row)
        _load(file_id)
        held = next((h for h in store.held_rows(con()) if h["file_id"] == file_id and h["source_row"] == row), None)
        field = fileview.FIXABLE.get(held["reason"]) if held else None
        if field is None:
            raise UserError("That row is not waiting for a value.", "Open the file again to see what is left.", 404)
        if not value or len(value) > 60:
            raise UserError("Type the value for this row.", "Up to 60 characters.")
        if field == "time" and build.normalize_time(value) is None:
            raise UserError(f'"{value}" is not a time LotTrail can read.', "Type it like 2021-05-04 16:15.")
        store.save_correction(con(), file_id, row, field, value)
        return _reread(file_id)


def undo_row(file_id, source_row):
    """Take back what was typed for a row. It is held back again."""
    with _lock:
        row = _row_number(source_row)
        _load(file_id)
        typed = store.corrections(con(), file_id).get(row)
        if not typed:
            raise UserError("Nothing was typed for that row.", "Open the file again to see what is left.", 404)
        for field in typed:
            store.save_correction(con(), file_id, row, field, None)
        return _reread(file_id)


def _reread(file_id):
    rec = _load(file_id)
    table, fmt, *_ = file_parts(file_id)
    built = _built(table, fmt, file_id)
    store.replace_file(con(), file_id, built["entries"], built["held"])
    rec.update(entries=len(built["entries"]), held=len(built["held"]))
    counters = store.get_counters(con(), file_id) or {}
    store.save_counters(con(), file_id, dict(counters, entries=rec["entries"], rows_held=rec["held"]))
    _save(rec)
    return _saved(rec)


# Sample files

SAMPLES = Path(__file__).resolve().parent.parent / "fixtures"
SAMPLE_FILES = ("shift1_log.csv", "shift2_export.csv", "shift3.xlsx")
SAMPLE_ANSWERS = {"duplicate": "3"}  # Prod Dt is the time, not Logged


def samples():
    """Samples need the saved Granite answers, and only an empty app offers them."""
    return {"offered": granite.is_demo() and not _all_records()}


def load_samples():
    """Read the three sample logs and answer the questions the way DEMO.md does."""
    with _lock:
        if not samples()["offered"]:
            raise UserError("The sample files can't be loaded here.", "Remove the other files first.", 409)
        for name in SAMPLE_FILES:
            result = process(save_upload(name, (SAMPLES / name).read_bytes()))
            if result["status"] == "needs_check":
                apply_answers(result["file_id"], [
                    {"question_id": q["question_id"], "value": q["preselected"] or SAMPLE_ANSWERS.get(q["kind"])}
                    for q in result["questions"]])
    return {"message": (SAMPLES / "buyer_message.txt").read_text().strip()}


# Read-only views of a file

def _steps(rec):
    order = ["header", "granite", "cleaning", "records"]
    current = rec.get("step", "done")
    done_upto = 4 if current == "done" else order.index(current)
    if rec["status"] == "needs_check":
        done_upto = 2
    out = []
    for i, s in enumerate(order):
        if s == "granite" and rec.get("recognized"):
            state = "not_needed"
        elif i < done_upto:
            state = "done"
        elif i == done_upto and rec["status"] == "working":
            state = "current"
        else:
            state = "waiting"
        out.append({"step": s, "state": state, "title": STEP_TITLES[s], "detail": _step_detail(rec, s)})
    return out


def _step_detail(rec, s):
    t = rec.get("timings", {}).get(s, 0)
    if s == "header":
        return f"{rec.get('data_rows', 0)} data rows, {t} s."
    if s == "granite":
        return "Recognized from a file you checked earlier." if rec.get("recognized") else \
            f"What {len(rec.get('profiles') or [])} columns mean, {t} s."
    if s == "cleaning":
        return f"{t} s."
    return f"{rec.get('entries', 0)} records, {rec.get('held', 0)} held back."


def _sentence(rec):
    s = rec["status"]
    if s == "working":
        return WORKING.get(rec.get("step"), "Working...")
    if s == "needs_check":
        n = len(rec.get("questions") or [])
        return f"New layout. {n} thing{'s' if n != 1 else ''} to check."
    if s == "ready":
        if rec.get("recognized"):
            return "Recognized from a file you checked earlier."
        n = rec.get("checked", 0)
        return f"New layout. You checked {n} thing{'s' if n != 1 else ''}."
    return (rec.get("error") or {}).get("message", "Something went wrong.")


def file_result(rec):
    return {"file_id": rec["file_id"], "source_file": rec["source_file"], "recognized": rec.get("recognized", False),
            "format_id": rec.get("format_id"), "status": rec["status"], "questions": rec.get("questions", []),
            "matched": rec.get("matched", []), "new_columns": rec.get("new_columns", []), "steps": _steps(rec),
            "timings": rec["timings"], "fell_back": rec.get("fell_back", False)}


def file_status(file_id):
    rec = _load(file_id)
    return {"file_id": file_id, "source_file": rec["source_file"], "status": rec["status"],
            "step": rec.get("step", "done"), "sentence": _sentence(rec), "steps": _steps(rec),
            "error": rec.get("error")}


def file_rows():
    return [{"file_id": r["file_id"], "source_file": r["source_file"], "status": r["status"],
             "sentence": _sentence(r), "entries": r.get("entries", 0), "held": r.get("held", 0)}
            for r in _all_records()]


def file_detail(file_id):
    rec = _load(file_id)
    return {"file_id": file_id, "source_file": rec["source_file"], "recognized": rec.get("recognized", False),
            "steps": _steps(rec), "counters": store.get_counters(con(), file_id) or {}}


def file_exchanges(file_id):
    _load(file_id)
    return store.exchanges(con(), file_id)


def file_parts(file_id):
    """What See the file needs: the raw table, the format, matched columns, entries and held rows."""
    rec = _load(file_id)
    table = reader.read_table(rec["path"], rec["source_file"])
    fmt = None
    if rec.get("format_id"):
        fmt = next((f for f in formats.load_formats(str(data_dir() / "formats"))
                    if f["format_id"] == rec["format_id"]), None)
    if fmt and rec.get("recognized"):
        # The saved format is keyed by the first file's headers; this file may spell them differently.
        fmt = dict(fmt, mapping={m["header"]: m["field"] for m in rec.get("matched", [])})
    entries = store.file_entries(con(), file_id)
    held = [h for h in store.held_rows(con()) if h["file_id"] == file_id]
    return table, fmt, rec.get("matched", []), entries, held


# Find a record

LOT_LIKE = re.compile(r"^[A-Za-z0-9-]{1,12}$")


MAX_QUESTION = 300
VALUE_SEARCH_MAX = 60   # longer text, or text with line breaks, is a message for Granite
VALUE_SEARCH_LIMIT = 50
_SKIP_KEYS = {"entry_id", "file_id", "source_row", "original_row", "extra"}


def value_matches(text, entries):
    """Rows where any cell holds the text (case does not matter). Whole-cell matches come first.

    Looks at the original cell as written and at each cleaned value, so "Press 3", "B-220",
    an operator, an alarm code or a date all work.
    """
    needle = text.casefold()
    hits = []
    for e in entries:
        # Column names come from the file as written; cleaned values (a reformatted date)
        # only name their field when no original cell matched.
        where, exact = [], False
        raw = list((e.get("original_row") or {}).items()) + list((e.get("extra") or {}).items())
        clean = [(k, v) for k, v in e.items() if k not in _SKIP_KEYS]
        for group in (raw, clean):
            if where:
                break
            for name, value in group:
                if value is None or isinstance(value, (dict, list)):
                    continue
                cell = str(value).strip().casefold()
                if needle in cell:
                    exact = exact or cell == needle
                    if name not in where:
                        where.append(name)
        if where:
            hits.append((not exact, {"entry_id": e.get("entry_id"), "lot": e.get("lot"), "time": e.get("time"),
                                     "machine": e.get("machine"), "part": e.get("part"),
                                     "source_file": e.get("source_file"), "source_row": e.get("source_row"),
                                     "where": where}))
    hits.sort(key=lambda h: h[0])
    rows = [h[1] for h in hits]
    return {"text": text, "total": len(rows), "lots": len({r["lot"] for r in rows if r["lot"]}),
            "rows": rows[:VALUE_SEARCH_LIMIT]}


def ask(question):
    question = (question or "").strip()[:MAX_QUESTION]
    if not question:
        raise UserError("Type a question about your records.", "For example: Press 3 stops last week.")
    log = []
    reading = granite.ask_records(question, records.filter_options(con()), log=log)
    _save_exchanges(log)
    return reading


def find(text):
    text = (text or "").strip()
    if not text:
        raise UserError("Type a lot number or paste the buyer's message.", "Then press Find.")
    lots = store.lot_numbers(con())
    if text not in lots and "\n" not in text and len(text) <= VALUE_SEARCH_MAX:
        matches = value_matches(text, store.entries_with(con(), text))
        if matches["total"]:
            return {"reading": None, "history": None, "links": [], "lots_in_week": 0, "closest": [],
                    "matches": matches}
    if " " not in text and (text in lots or LOT_LIKE.match(text)):
        reading = {"found": True, "lot": text, "part": None, "problem": None, "source": "typed"}
    else:
        log = []
        reading = granite.read_request(text, log=log)
        _save_exchanges(log)
    lot = reading.get("lot")
    history = store.lot_history(con(), lot) if lot else None
    if not history:
        closest = [m[0] for m in fuzz_process.extract(lot, lots, limit=3)] if lot and lots else []
        return {"reading": reading, "history": None, "links": [], "lots_in_week": 0, "closest": closest,
                "matches": None}
    if reading["source"] == "typed":
        reading["part"] = history.get("part")
    hours = settings()["window_hours"]
    found = risk.find_links(lot, store.entries_around(con(), lot, hours), window_hours=hours)
    return {"reading": reading, "history": history, "links": found["links"],
            "lots_in_week": found["lots_in_week"], "closest": [], "matches": None}


def draft(lot, reading):
    history = store.lot_history(con(), lot) if lot else None
    if not history:
        raise UserError("No records were found for that lot.", "Find the lot first, then draft the reply.", 404)
    hours = settings()["window_hours"]
    found = risk.find_links(lot, store.entries_around(con(), lot, hours), window_hours=hours)
    log = []
    out = granite.draft_reply(reading, history, found, log=log)
    _save_exchanges(log)
    return out


def held():
    return store.held_rows(con())


# Settings

def settings():
    p = data_dir() / "settings.json"
    if p.exists():
        return {**DEFAULT_SETTINGS, **json.loads(p.read_text())}
    return dict(DEFAULT_SETTINGS)


def save_settings(new):
    s = settings()
    if "window_hours" in new:
        try:
            s["window_hours"] = max(0.5, min(48.0, float(new["window_hours"])))
        except (TypeError, ValueError):
            raise UserError("The time window must be a number of hours.", "Type a number like 4.")
    if "hand_time_minutes" in new:
        v = new["hand_time_minutes"]
        try:
            s["hand_time_minutes"] = None if v in (None, "") else max(0.0, float(v))
        except (TypeError, ValueError):
            raise UserError("The hand time must be a number of minutes.", "Type a number like 45, or leave it empty.")
    _write(data_dir() / "settings.json", s)
    return s
