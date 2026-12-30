"""Turning a person's answers into a saved layout, correcting a recognized
file, and the cells a person fills in by hand on a held-back row.
"""
import time

from backend import build, export, fileview, formats, granite, reader, store
from backend.pipeline.core import (
    UserError,
    _all_records,
    _build_and_store,
    _built,
    _load,
    _lock,
    _now,
    _save,
    _save_known,
    con,
    data_dir,
)
from backend.pipeline.imports import _recognized
from backend.pipeline.views import file_parts, file_result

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
    if matched == rec["matched"]:
        return _saved(rec)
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
