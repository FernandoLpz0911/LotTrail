"""SQLite store: entries, held-back rows, Granite exchanges, counters. Each shape is kept as JSON.

The app keeps one connection for the process and FastAPI serves sync routes from a thread
pool, so reads and writes can land at the same moment. Two things keep that safe: WAL mode,
so a reader never blocks the writer, and a single lock around every call, so the shared
connection is only ever used by one thread at a time. Before this, uploading while someone
read the records returned 500s.
"""
import json
import sqlite3
import threading

_SCHEMA = """
CREATE TABLE IF NOT EXISTS entries (entry_id TEXT PRIMARY KEY, lot TEXT, time TEXT,
  source_file TEXT, source_row INTEGER, body TEXT);
CREATE INDEX IF NOT EXISTS entries_lot ON entries (lot);
CREATE TABLE IF NOT EXISTS held (file_id TEXT, source_row INTEGER, body TEXT, PRIMARY KEY (file_id, source_row));
CREATE TABLE IF NOT EXISTS exchanges (seq INTEGER PRIMARY KEY AUTOINCREMENT, file_id TEXT, body TEXT);
CREATE TABLE IF NOT EXISTS counters (file_id TEXT PRIMARY KEY, body TEXT);
"""
_ORDER = "ORDER BY time, source_file, source_row"

# One lock for the whole module: the process shares a single connection, so only one thread
# may touch it at a time. RLock so a guarded call made from inside another is still safe.
_LOCK = threading.RLock()


def connect(db_path):
    con = sqlite3.connect(db_path, check_same_thread=False)
    # WAL lets reads and the one writer run together; busy_timeout waits briefly for a lock
    # rather than failing straight away.
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=5000")
    con.executescript(_SCHEMA)
    return con


def _bodies(con, sql, args=()):
    return [json.loads(r[0]) for r in con.execute(sql, args)]


def save_entries(con, entries):
    with _LOCK:
        con.executemany("INSERT OR REPLACE INTO entries VALUES (?,?,?,?,?,?)",
                        [(e["entry_id"], e["lot"], e["time"], e["source_file"], e["source_row"], json.dumps(e))
                         for e in entries])
        con.commit()


def save_held(con, held):
    with _LOCK:
        con.executemany("INSERT OR REPLACE INTO held VALUES (?,?,?)",
                        [(h["file_id"], h["source_row"], json.dumps(h)) for h in held])
        con.commit()


def lot_history(con, lot):
    with _LOCK:
        entries = _bodies(con, f"SELECT body FROM entries WHERE lot=? {_ORDER}", (lot,))
    if not entries:
        return None
    return {"lot": lot, "part": entries[0].get("part"), "entries": entries}


def all_entries(con):
    with _LOCK:
        return _bodies(con, f"SELECT body FROM entries {_ORDER}")


def held_rows(con):
    with _LOCK:
        return _bodies(con, "SELECT body FROM held ORDER BY file_id, source_row")


def lot_numbers(con):
    with _LOCK:
        return [r[0] for r in con.execute("SELECT DISTINCT lot FROM entries ORDER BY lot")]


def delete_file(con, file_id):
    with _LOCK:
        con.execute("DELETE FROM entries WHERE json_extract(body, '$.file_id') = ?", (file_id,))
        for table in ("held", "exchanges", "counters"):
            con.execute(f"DELETE FROM {table} WHERE file_id = ?", (file_id,))
        con.commit()


def save_exchange(con, exchange):
    with _LOCK:
        con.execute("INSERT INTO exchanges (file_id, body) VALUES (?,?)", (exchange.get("file_id"), json.dumps(exchange)))
        con.commit()


def exchanges(con, file_id):
    with _LOCK:
        return _bodies(con, "SELECT body FROM exchanges WHERE file_id=? ORDER BY seq", (file_id,))


def save_counters(con, file_id, counters):
    with _LOCK:
        con.execute("INSERT OR REPLACE INTO counters VALUES (?,?)", (file_id, json.dumps(counters)))
        con.commit()


def get_counters(con, file_id):
    with _LOCK:
        rows = _bodies(con, "SELECT body FROM counters WHERE file_id=?", (file_id,))
    return rows[0] if rows else None
