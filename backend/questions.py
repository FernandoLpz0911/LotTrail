"""Read a question about the records without AI. Used in the demo and whenever Granite fails."""
import re
from datetime import date, timedelta

ANY_STOP = "any"
_MONTHS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
_MONTH_DAY = re.compile(r"\b(" + "|".join(_MONTHS) + r")[a-z]*\.? (\d{1,2})(?:st|nd|rd|th)?\b(?:,? (\d{4}))?")


def _named(text, values):
    """The option the question names, longest first so Press 12 is not read as Press 1."""
    for value in sorted(values, key=len, reverse=True):
        if re.search(rf"(?<!\w){re.escape(value.lower())}(?!\w)", text):
            return value
    return None


def _stop(text, stops):
    named = _named(text, stops)
    if named:
        return named
    code = re.search(r"\b(?:code|stop|alarm)\s*#?\s*(\d+)\b", text)
    if code:
        return next((s for s in stops if re.sub(r"\D", "", s).lstrip("0") == code[1].lstrip("0")), None)
    return ANY_STOP if re.search(r"\b(stops?|stopped|alarms?)\b", text) else None


def _dates(text, newest):
    """Relative dates count back from the newest record, since the files can be from any year."""
    found = []
    for y, m, d in re.findall(r"\b(\d{4})-(\d{2})-(\d{2})\b", text):
        found.append((int(y), int(m), int(d)))
    for name, d, y in _MONTH_DAY.findall(text):
        found.append((int(y or newest.year), _MONTHS[name], int(d)))
    try:
        days = sorted(date(*parts) for parts in found)
    except ValueError:
        return None, None
    if days:
        if len(days) == 1 and re.search(r"\b(since|after|from)\b", text):
            return days[0], None
        if len(days) == 1 and re.search(r"\b(before|until|by)\b", text):
            return None, days[0]
        return days[0], days[-1]
    if "yesterday" in text:
        return newest - timedelta(days=1), newest - timedelta(days=1)
    if "today" in text:
        return newest, newest
    if re.search(r"\b(last|past|this) week\b", text):
        return newest - timedelta(days=6), newest
    return None, None


def read_question(question, options):
    text = " ".join(question.lower().split())
    start = end = None
    if options.get("date_max"):
        start, end = _dates(text, date.fromisoformat(options["date_max"]))
    lot = re.search(r"\blot\s*#?\s*(\w*\d[\w-]*)", question, re.I)
    code = re.search(r"\b[A-Z]{1,3}-\d+\b", question)
    return {"q": lot[1] if lot else code[0] if code else None,
            "machine": _named(text, options["machine"]),
            "shift": _shift(text, options["shift"]),
            "stop": _stop(text, options["stop"]),
            "date_from": start.isoformat() if start else None,
            "date_to": end.isoformat() if end else None}


def _shift(text, shifts):
    said = re.search(r"\b(\w+) shift\b|\bshift (\w+)\b", text)
    return _named(said[1] or said[2], shifts) if said else None
