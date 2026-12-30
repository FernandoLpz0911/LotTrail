"""The two saved settings: the time window that links lots, and the optional
hand time. Kept in DATA_DIR/settings.json.
"""
import json

from backend.pipeline.core import UserError, _write, data_dir

DEFAULT_SETTINGS = {"window_hours": 4, "hand_time_minutes": None}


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
