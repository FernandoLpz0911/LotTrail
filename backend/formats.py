import json
import os
import re

from rapidfuzz import fuzz

THRESHOLD = 80


def _no_match():
    return {"matched": False, "format_id": None, "header_map": {},
            "new_columns": [], "missing_columns": []}


def _key(text):
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def _format_number(format_id):
    return int(format_id[3:])


def save_format(fmt, folder):
    """Save a layout. One that already has a format_id replaces the saved copy."""
    os.makedirs(folder, exist_ok=True)
    numbers = [_format_number(f[:-5]) for f in os.listdir(folder)
               if re.match(r"fmt\d+\.json$", f)]
    saved = dict(fmt, format_id=fmt.get("format_id") or f"fmt{max(numbers, default=0) + 1}")
    path = os.path.join(folder, saved["format_id"] + ".json")
    with open(path + ".new", "w", encoding="utf-8") as f:
        json.dump(saved, f, indent=2)
    os.replace(path + ".new", path)
    return saved


def load_formats(folder):
    if not os.path.isdir(folder):
        return []
    names = [f for f in os.listdir(folder) if re.match(r"fmt\d+\.json$", f)]
    formats = []
    for name in names:
        with open(os.path.join(folder, name), encoding="utf-8") as f:
            formats.append(json.load(f))
    return sorted(formats, key=lambda fmt: _format_number(fmt["format_id"]))


def _match_one(headers, fmt):
    # Closest pairs first, so "Time" is not taken by "Time 2" when both are there.
    pairs = sorted(((fuzz.ratio(_key(h), _key(f)), h == f, -i, -j, h, f)
                    for i, f in enumerate(fmt["headers"]) for j, h in enumerate(headers)), reverse=True)
    header_map, total = {}, 0
    for score, _, _, _, h, f in pairs:
        if score < THRESHOLD:
            break
        if h not in header_map and f not in header_map.values():
            header_map[h] = f
            total += score
    missing = [f for f in fmt["headers"] if f not in header_map.values()]
    if any(fmt["mapping"][f] != "extra" for f in missing):
        return _no_match(), 0
    new = [h for h in headers if h not in header_map]
    return {
        "matched": True,
        "format_id": fmt["format_id"],
        "header_map": header_map,
        "new_columns": new,
        "missing_columns": missing,
    }, total / (len(header_map) + len(missing) + len(new))


def match_format(headers, formats):
    """The saved layout closest to these headers. When two are equally close, the newer one."""
    best, best_score = _no_match(), 0
    for fmt in formats:
        result, score = _match_one(headers, fmt)
        if result["matched"] and score >= best_score:
            best, best_score = result, score
    return best
