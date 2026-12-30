import csv
import io
import math
from datetime import datetime
from pathlib import Path

import pandas as pd


def _cell_text(value) -> str:
    if pd.isna(value):
        return ""
    if isinstance(value, datetime):
        if value.hour == 0 and value.minute == 0:
            return value.strftime("%Y-%m-%d")
        return value.strftime("%Y-%m-%d %H:%M")
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _grid(path: str) -> list[list[str]]:
    if Path(path).suffix.lower() in (".xlsx", ".xls"):
        frame = pd.read_excel(path, header=None, sheet_name=0, dtype=object)
        return [[_cell_text(v) for v in row] for row in frame.values.tolist()]
    data = Path(path).read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        # Excel's plain "CSV" option on Windows does not write UTF-8.
        text = data.decode("cp1252", errors="replace")
    return [row for row in csv.reader(io.StringIO(text, newline=""))]


def _filled(cells: list[str]) -> int:
    return sum(1 for c in cells if c.strip() != "")


def _find_header(grid: list[list[str]]) -> int:
    width = max((_filled(r) for r in grid), default=0)
    need = max(1, math.ceil(width / 2))
    for i, row in enumerate(grid):
        if _filled(row) >= need:
            return i
    return len(grid)


def _name_columns(headers: list[str], width: int) -> list[str]:
    """Give every column its own name, since rows are stored by column name.

    Two columns called Note would otherwise keep only the second one.
    """
    names, seen = [], {h for h in headers if h.strip()}
    used = set()
    for i in range(width):
        base = headers[i] if i < len(headers) and headers[i].strip() else f"Column {i + 1}"
        name, n = base, 2
        while name in used or (name != base and name in seen):
            name, n = f"{base} ({n})", n + 1
        used.add(name)
        names.append(name)
    return names


def _last_filled(cells: list[str]) -> int:
    return max((i + 1 for i, c in enumerate(cells) if c.strip()), default=0)


def _skip(source_row: int, cells: list[str]) -> dict:
    if _filled(cells) == 0:
        return {"source_row": source_row, "reason": "blank", "text": ""}
    text = " ".join(c.strip() for c in cells if c.strip())
    return {"source_row": source_row, "reason": "title", "text": text}


def read_table(path: str, source_file: str) -> dict:
    grid = _grid(path)
    h = _find_header(grid)
    # Rows can be wider than the header, like a remark typed in a column with no name.
    width = max((_last_filled(r) for r in grid[h:]), default=0)
    headers = _name_columns(grid[h], width) if width else []

    skipped = [_skip(i + 1, grid[i]) for i in range(h)]
    rows, source_rows = [], []
    for i in range(h + 1, len(grid)):
        cells = grid[i]
        if _filled(cells) == 0:
            skipped.append({"source_row": i + 1, "reason": "blank", "text": ""})
        else:
            rows.append((cells + [""] * width)[:width])
            source_rows.append(i + 1)

    return {
        "source_file": source_file,
        "header_row": h + 1 if headers else 0,
        "skipped": skipped,
        "headers": headers,
        "rows": rows,
        "source_rows": source_rows,
    }
