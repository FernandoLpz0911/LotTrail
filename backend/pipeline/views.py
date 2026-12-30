"""Read-only views of a file: the step list, the one-line sentence, and the
shapes the Files list, the status poll and See the file read back.
"""
from backend import formats, reader, store
from backend.pipeline.core import _all_records, _load, con, data_dir

STEP_TITLES = {"header": "Found the header", "granite": "Asked IBM Granite",
               "cleaning": "Cleaned the values", "records": "Built the records"}
WORKING = {"header": "Finding the header...", "granite": "Asking IBM Granite what the columns mean...",
           "cleaning": "Cleaning the values...", "records": "Building the records..."}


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
