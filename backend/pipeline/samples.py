"""The three sample logs an empty app offers, answered the way DEMO.md does."""
from pathlib import Path

from backend import granite
from backend.pipeline.core import UserError, _all_records, _lock
from backend.pipeline.imports import process, save_upload
from backend.pipeline.layouts import apply_answers

SAMPLES = Path(__file__).resolve().parent.parent.parent / "fixtures"
SAMPLE_FILES = ("shift1_log.csv", "shift2_export.csv", "shift3.xlsx")
SAMPLE_ANSWERS = {"duplicate": "3"}  # Prod Dt is the time, not Logged


def samples():
    """Samples need the saved Granite answers, and only an empty app offers them."""
    return {"offered": granite.is_demo() and not _all_records()}


def load_samples():
    """Read the three sample logs and answer the questions the way DEMO.md does."""
    with _lock:
        if not samples()["offered"]:
            raise UserError("The sample files can't be loaded here.", "Remove the other files first.", 409)
        for name in SAMPLE_FILES:
            result = process(save_upload(name, (SAMPLES / name).read_bytes()))
            if result["status"] == "needs_check":
                apply_answers(result["file_id"], [
                    {"question_id": q["question_id"], "value": q["preselected"] or SAMPLE_ANSWERS.get(q["kind"])}
                    for q in result["questions"]])
    return {"message": (SAMPLES / "buyer_message.txt").read_text().strip()}
