"""Glue used by main.py: upload, check answers, build, store, find, draft.

The work is split across small modules; this package re-exports the functions
the routes call so ``pipeline.find``, ``pipeline.apply_answers`` and the rest
keep working as before.
"""
from backend.pipeline.core import UserError, _load, clear_all, con, delete_file
from backend.pipeline.imports import read_upload
from backend.pipeline.layouts import apply_answers, file_questions, fix_row, undo_row
from backend.pipeline.samples import load_samples, samples
from backend.pipeline.search import ask, draft, find, held, value_matches
from backend.pipeline.settings import save_settings, settings
from backend.pipeline.views import file_detail, file_exchanges, file_parts, file_rows, file_status

__all__ = [
    "UserError", "_load", "clear_all", "con", "delete_file", "read_upload", "apply_answers",
    "file_questions", "fix_row", "undo_row", "load_samples", "samples", "ask",
    "draft", "find", "held", "value_matches", "save_settings", "settings", "file_detail",
    "file_exchanges", "file_parts", "file_rows", "file_status",
]
