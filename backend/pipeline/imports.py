"""Reading an uploaded file: save it, find the header, ask Granite what the
columns mean (or recognize a saved layout), and turn it into records.
"""
import time
from pathlib import Path

from backend import formats, granite, progress, reader, review, types
from backend.pipeline.core import (
    UserError,
    _build_and_store,
    _fail,
    _lock,
    _next_file_id,
    _save,
    _save_exchanges,
    _set_step,
    data_dir,
)
from backend.pipeline.views import file_result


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


def _recognized(rec, table, match):
    fmt = next(f for f in formats.load_formats(str(data_dir() / "formats")) if f["format_id"] == match["format_id"])
    mapping = {h: fmt["mapping"].get(match["header_map"].get(h), "extra") for h in table["headers"]}
    rec.update({"recognized": True, "format_id": fmt["format_id"], "new_columns": match["new_columns"],
                "questions": [], "fell_back": False, "granite_used": False,
                "matched": [{"position": i, "header": h, "field": mapping[h], "decided_by": "format"}
                            for i, h in enumerate(table["headers"])]})
    _build_and_store(rec, table, dict(fmt, headers=table["headers"], mapping=mapping), columns_right=None)
    return file_result(rec)
