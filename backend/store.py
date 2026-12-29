"""SQLite store: entries, held-back rows, Granite exchanges, counters. Each shape is kept as JSON."""
import json
import sqlite3
from datetime import datetime, timedelta

_SCHEMA = """
CREATE TABLE IF NOT EXISTS entries (entry_id TEXT PRIMARY KEY, lot TEXT, time TEXT,
  source_file TEXT, source_row INTEGER, body TEXT);
CREATE INDEX IF NOT EXISTS entries_lot ON entries (lot);
CREATE INDEX IF NOT EXISTS entries_time ON entries (time);
CREATE TABLE IF NOT EXISTS held (file_id TEXT, source_row INTEGER, body TEXT, PRIMARY KEY (file_id, source_row));
CREATE TABLE IF NOT EXISTS exchanges (seq INTEGER PRIMARY KEY AUTOINCREMENT, file_id TEXT, body TEXT);
CREATE TABLE IF NOT EXISTS counters (file_id TEXT PRIMARY KEY, body TEXT);
-- What a person typed for a cell that could not be read. Rows are only added, so the newest one counts
-- and a NULL value takes it back. The cell as the file had it stays in original_row.
CREATE TABLE IF NOT EXISTS corrections (seq INTEGER PRIMARY KEY AUTOINCREMENT, file_id TEXT NOT NULL,
  source_row INTEGER NOT NULL, field TEXT NOT NULL, value TEXT, at TEXT NOT NULL);
"""
_ORDER = "ORDER BY time, source_file, source_row"


def connect(db_path):
    con = sqlite3.connect(db_path, timeout=30)
    con.execute("PRAGMA journal_mode=WAL")  # reads carry on while a file is being saved
    con.executescript(_SCHEMA)
    return con


def _bodies(con, sql, args=()):
    return [json.loads(r[0]) for r in con.execute(sql, args)]


def _file_range(file_id):
    """Entry IDs of one file run from f1-r to f1-s, so the primary key finds them."""
    return f"{file_id}-r", f"{file_id}-s"


def save_entries(con, entries):
    with con:
        con.executemany("INSERT OR REPLACE INTO entries VALUES (?,?,?,?,?,?)",
                        [(e["entry_id"], e["lot"], e["time"], e["source_file"], e["source_row"], json.dumps(e))
                         for e in entries])


def save_held(con, held):
    with con:
        con.executemany("INSERT OR REPLACE INTO held VALUES (?,?,?)",
                        [(h["file_id"], h["source_row"], json.dumps(h)) for h in held])


def replace_file(con, file_id, entries, held):
    """Swap in one file's records. Either all of them change or none do."""
    with con:
        con.execute("DELETE FROM entries WHERE entry_id >= ? AND entry_id < ?", _file_range(file_id))
        con.execute("DELETE FROM held WHERE file_id = ?", (file_id,))
        con.executemany("INSERT INTO entries VALUES (?,?,?,?,?,?)",
                        [(e["entry_id"], e["lot"], e["time"], e["source_file"], e["source_row"], json.dumps(e))
                         for e in entries])
        con.executemany("INSERT INTO held VALUES (?,?,?)",
                        [(h["file_id"], h["source_row"], json.dumps(h)) for h in held])


def lot_history(con, lot):
    entries = _bodies(con, f"SELECT body FROM entries WHERE lot=? {_ORDER}", (lot,))
    if not entries:
        return None
    return {"lot": lot, "part": entries[0].get("part"), "entries": entries}


def all_entries(con):
    return _bodies(con, f"SELECT body FROM entries {_ORDER}")


def file_entries(con, file_id):
    return _bodies(con, f"SELECT body FROM entries WHERE entry_id >= ? AND entry_id < ? {_ORDER}", _file_range(file_id))


def entries_with(con, text):
    """Entries whose stored text might hold this value. The caller checks the cells."""
    if not text.isascii() or any(c in text for c in '"\\') or not text.isprintable():
        return all_entries(con)  # stored escaped, so a plain text search would miss it
    return _bodies(con, f"SELECT body FROM entries WHERE instr(lower(body), ?) > 0 {_ORDER}", (text.lower(),))


def entries_around(con, lot, window_hours):
    """Everything in the weeks a lot was made, plus the search window on each side."""
    first, last = con.execute("SELECT min(time), max(time) FROM entries WHERE lot = ?", (lot,)).fetchone()
    if not first:
        return []
    window = timedelta(hours=window_hours)
    first, last = datetime.fromisoformat(first), datetime.fromisoformat(last)
    monday = (first - timedelta(days=first.weekday())).replace(hour=0, minute=0)
    start = min(monday, first - window)
    end = max(monday + timedelta(days=7), last + max(window, timedelta(days=1)))
    return _bodies(con, f"SELECT body FROM entries WHERE time >= ? AND time <= ? {_ORDER}",
                   (start.isoformat(timespec="minutes"), end.isoformat(timespec="minutes")))


def held_rows(con):
    return _bodies(con, "SELECT body FROM held ORDER BY file_id, source_row")


def lot_numbers(con):
    return [r[0] for r in con.execute("SELECT DISTINCT lot FROM entries ORDER BY lot")]


def delete_file(con, file_id):
    with con:
        con.execute("DELETE FROM entries WHERE entry_id >= ? AND entry_id < ?", _file_range(file_id))
        for table in ("held", "exchanges", "counters", "corrections"):
            con.execute(f"DELETE FROM {table} WHERE file_id = ?", (file_id,))


def save_correction(con, file_id, source_row, field, value):
    with con:
        con.execute("INSERT INTO corrections (file_id, source_row, field, value, at) VALUES (?,?,?,?,?)",
                    (file_id, source_row, field, value, datetime.now().isoformat(timespec="seconds")))


def corrections(con, file_id):
    """What people typed for one file, as {row: {field: value}}."""
    typed = {}
    for row, field, value in con.execute(
            "SELECT source_row, field, value FROM corrections WHERE file_id = ? ORDER BY seq", (file_id,)):
        typed.setdefault(row, {})[field] = value
    kept = {row: {f: v for f, v in fields.items() if v is not None} for row, fields in typed.items()}
    return {row: fields for row, fields in kept.items() if fields}


def save_exchange(con, exchange):
    con.execute("INSERT INTO exchanges (file_id, body) VALUES (?,?)", (exchange.get("file_id"), json.dumps(exchange)))
    con.commit()


def exchanges(con, file_id):
    return _bodies(con, "SELECT body FROM exchanges WHERE file_id=? ORDER BY seq", (file_id,))


def save_counters(con, file_id, counters):
    con.execute("INSERT OR REPLACE INTO counters VALUES (?,?)", (file_id, json.dumps(counters)))
    con.commit()


def get_counters(con, file_id):
    rows = _bodies(con, "SELECT body FROM counters WHERE file_id=?", (file_id,))
    return rows[0] if rows else None
