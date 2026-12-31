"""Routes. Each route calls the pipeline."""
import asyncio
import logging
import mimetypes
import os
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, File, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from backend import export, fileview, pipeline, records
from backend.granite import is_demo
from backend.pipeline import UserError
from backend.timeline import lot_timeline

ROOT = Path(__file__).resolve().parent.parent
BUILT_FRONTEND = ROOT / "frontend" / "dist"
MAX_UPLOAD_MB = 5


def _load_env():
    """Read .env (git-ignored) into the environment, without overriding real env vars."""
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _reset_hours():
    return float(os.environ.get("DEMO_RESET_HOURS") or 0)


async def _reset_every(hours):
    while True:
        await asyncio.sleep(hours * 3600)
        try:
            await run_in_threadpool(pipeline.clear_all)
        except Exception:  # one failed clear must not stop the later ones
            logging.exception("The demo data could not be cleared. Trying again in %g hours.", hours)


@asynccontextmanager
async def _lifespan(app):
    hours = _reset_hours()
    if hours <= 0:
        yield
        return
    await run_in_threadpool(pipeline.clear_all, starting=True)
    task = asyncio.create_task(_reset_every(hours))
    yield
    task.cancel()


_load_env()
app = FastAPI(lifespan=_lifespan)


@app.exception_handler(UserError)
async def user_error(request, exc: UserError):
    return JSONResponse(status_code=exc.status, content={"error": {"message": exc.message, "fix": exc.fix}})


@app.exception_handler(Exception)
async def any_error(request, exc: Exception):
    return JSONResponse(status_code=500, content={"error": {
        "message": "Something went wrong on our side.", "fix": "Try again. If it keeps happening, restart the app."}})


@app.post("/api/files")
async def upload(file: UploadFile = File(...)):
    limit = MAX_UPLOAD_MB * 1024 * 1024
    content = await file.read(limit + 1)
    if len(content) > limit:
        raise UserError(f"This file is larger than {MAX_UPLOAD_MB} MB.",
                        "Split it into smaller files and drop them one at a time.", 413)
    # Reading a file can wait on Granite, so it runs in a thread and the status route stays free.
    return await run_in_threadpool(pipeline.read_upload, file.filename, content)


@app.get("/api/files")
def list_files():
    return pipeline.file_rows()


@app.delete("/api/files/{file_id}")
def delete_file(file_id: str):
    return pipeline.delete_file(file_id)


@app.get("/api/files/{file_id}/status")
def status(file_id: str):
    return pipeline.file_status(file_id)


@app.post("/api/files/{file_id}/answers")
async def answers(file_id: str, request: Request):
    body = await request.json()
    return await run_in_threadpool(pipeline.apply_answers, file_id, body.get("answers") or [], body.get("columns"))


@app.put("/api/files/{file_id}/rows/{source_row}")
async def fix_row(file_id: str, source_row: str, request: Request):
    return await run_in_threadpool(pipeline.fix_row, file_id, source_row, (await request.json()).get("value"))


@app.delete("/api/files/{file_id}/rows/{source_row}")
def undo_row(file_id: str, source_row: str):
    return pipeline.undo_row(file_id, source_row)


@app.get("/api/demo")
def demo():
    return {"saved_answers": is_demo(), "resets": _reset_hours() > 0}


@app.get("/api/samples")
def samples():
    return pipeline.samples()


@app.post("/api/samples")
def load_samples():
    return pipeline.load_samples()


@app.get("/api/files/{file_id}/questions")
def questions(file_id: str):
    return pipeline.file_questions(file_id)


@app.get("/api/files/{file_id}/detail")
def detail(file_id: str):
    return pipeline.file_detail(file_id)


@app.get("/api/files/{file_id}/granite")
def granite(file_id: str):
    return pipeline.file_exchanges(file_id)


@app.get("/api/files/{file_id}/view")
def view(file_id: str, q: str = None, column: int = None, value: str = None, kind: str = None):
    table, fmt, matched, entries, held = pipeline.file_parts(file_id)
    filters = {"q": q, "column": column, "value": value, "kind": kind}
    return fileview.file_view(table, fmt, matched, entries, held, file_id, filters)


@app.get("/api/files/{file_id}/download")
def download(file_id: str, version: str = "cleaned", format: str = "csv", dates: str = "iso",
             held: bool = False, q: str = None, column: int = None, value: str = None, kind: str = None):
    rec = pipeline._load(file_id)
    if version == "original":
        path = Path(rec["path"])
        data, name = path.read_bytes(), rec["source_file"]
        kind_ = mimetypes.guess_type(name)[0] or "application/octet-stream"
    else:
        table, fmt, matched, entries, held_rows = pipeline.file_parts(file_id)
        options = {"format": format, "dates": dates, "held": held, "q": q, "column": column,
                   "value": value, "kind": kind}
        data, name, kind_ = export.cleaned_file(table, fmt, matched, entries, held_rows, file_id, options)
    return Response(data, media_type=kind_,
                    headers={"Content-Disposition": _attachment(name)})


def _attachment(name):
    """A header that survives quotes and non-ASCII letters in the uploaded file's name."""
    plain = "".join(c if c.isascii() and c not in '"\\' else "_" for c in name)
    if plain == name:
        return f'attachment; filename="{name}"'
    return f'attachment; filename="{plain}"; filename*=UTF-8\'\'{quote(name)}'


@app.post("/api/find")
async def find(request: Request):
    return await run_in_threadpool(pipeline.find, (await request.json()).get("text"))


@app.post("/api/draft")
async def draft(request: Request):
    body = await request.json()
    return await run_in_threadpool(pipeline.draft, body.get("lot"), body.get("reading"))


@app.get("/api/held")
def held():
    return pipeline.held()


def _filters(request: Request):
    q = request.query_params
    f = {k: (q.get(k) or None) for k in ("q", "machine", "shift", "date_from", "date_to", "stop")}
    f["only_cleaned"] = q.get("only_cleaned") == "true"
    f["only_held"] = q.get("only_held") == "true"
    return f, q.get("page") or 1


@app.get("/api/records")
def records_page(request: Request):
    filters, page = _filters(request)
    return records.query_records(pipeline.con(), filters, page)


@app.get("/api/records.csv")
def records_csv(request: Request):
    filters, _ = _filters(request)
    return Response(records.records_csv(pipeline.con(), filters), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="records.csv"'})


@app.get("/api/timeline/{lot}")
def timeline(lot: str):
    return lot_timeline(pipeline.con(), lot, pipeline.settings()["window_hours"])


@app.post("/api/records/ask")
async def records_ask(request: Request):
    return await run_in_threadpool(pipeline.ask, (await request.json()).get("question"))


@app.get("/api/settings")
def get_settings():
    return pipeline.settings()


@app.put("/api/settings")
async def put_settings(request: Request):
    return pipeline.save_settings(await request.json())


# In development Vite serves the screens; in the Docker image this app does. Mounted last so /api wins.
if BUILT_FRONTEND.is_dir():
    app.mount("/", StaticFiles(directory=BUILT_FRONTEND, html=True))


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PORT", "8000")))
