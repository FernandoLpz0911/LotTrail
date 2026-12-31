"""Shared state used across the pipeline: paths, the SQLite connection,
the small JSON record per file, and the build-and-store step.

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

from backend import build, granite, progress, store

KNOWN_FIELDS = ("machine", "step", "part")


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


def clear_all(starting=False):
    """Remove all files, saved layouts and settings. A file still being read stays, with the layouts, until next
    time. When the server is starting, a file marked as being read was cut off, so it goes too."""
    with _lock:
        recs = _all_records()
        reading = [] if starting else [r for r in recs if r["status"] == "working"]
        for rec in recs:
            if rec not in reading:
                delete_file(rec["file_id"])
        if not reading:
            for path in (data_dir() / "formats").iterdir():
                path.unlink()
        (data_dir() / "settings.json").unlink(missing_ok=True)


def _all_records():
    recs = []
    for p in (data_dir() / "files").glob("f*.json"):
        try:
            recs.append(json.loads(p.read_text()))
        except FileNotFoundError:
            pass  # removed while the list was being read
    return sorted(recs, key=lambda r: int(r["file_id"][1:]))


def _next_file_id():
    """Never an ID that was used before, because a browser may still have the removed file open."""
    path = data_dir() / "last_id.json"
    last = json.loads(path.read_text()) if path.exists() else 0
    nums = [int(p.stem[1:]) for p in (data_dir() / "files").glob("f*.json")]
    new = max(nums + [last]) + 1
    _write(path, new)
    return f"f{new}"


def _now():
    return datetime.now().strftime("%Y-%m-%dT%H:%M")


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
