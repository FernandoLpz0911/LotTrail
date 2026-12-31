# LotTrail

[![CI](https://github.com/FernandoLpz0911/LotTrail/actions/workflows/ci.yml/badge.svg)](https://github.com/FernandoLpz0911/LotTrail/actions/workflows/ci.yml)

A small manufacturing shop often keeps each shift's production log in a different layout. When
a buyer reports a bad lot, someone has to piece its history together from several spreadsheets.
LotTrail turns those files into one set of records and finds the lot's whole history from the
buyer's message.

![A buyer's message matched to lot 4417, with each production step, its source row, and a timeline of the machine that day](docs/screenshot.png)

**Live demo:** https://lottrail-demo.onrender.com — it opens with three sample files you can explore. On the free plan the first load can take a moment while the service wakes up.

A 60-second walkthrough is in [docs/lottrail-demo.mp4](docs/lottrail-demo.mp4).

## How it works

1. Read the file. IBM Granite sees the column names, a few sample values, and the
   machine, step and part names. It suggests what each column means and which spellings are the
   same thing. Values in columns that look like people's names or notes are sent as a pattern,
   so OP-411 goes out as AA-000.
2. Ask when unsure. A person answers a few plain questions. The layout is remembered, so the
   next file like it needs none. "Change answers" on the file list fixes a wrong answer, and
   files read with the same layout are read again.
3. Hold back what can't be read. A row with an unreadable time or a missing lot number is
   set aside with the reason, never guessed. You can type the missing value on "See the file",
   and undo it. The original cell is kept.
4. Answer the buyer. Paste the message to see the lot's machine, time, operator and stop
   codes, each with the file and row it came from, plus other lots worth checking. Granite
   drafts a reply from those records only, so for this step it does see the operator ID.
5. Ask your records. "Press 3 stops last week" becomes filters you can see and change. Granite
   may only use machines, shifts and stop codes that are in the records. In the demo, or if
   Granite fails, plain rules read the question instead.

The backend is FastAPI and SQLite; the frontend is React with IBM's Carbon components. The same
questions can be asked in chat through [watsonx Orchestrate](orchestrate/README.md).

## Run the demo

```bash
docker build -t lottrail .
docker run -p 8000:8000 lottrail
```

Open http://localhost:8000 and press "Load the sample files", then Find. To see how a new file is
read, follow [DEMO.md](DEMO.md) with the files in `fixtures/` instead. The demo replays saved Granite answers, so it needs no credentials, but it only
gives sensible results for those sample files. Its data is lost when the container is removed.

## Put it online

`render.yaml` is a Render Blueprint: connect this repo on render.com, pick the free plan, and it builds the Dockerfile and runs a demo with nothing to fill in. The demo replays saved Granite answers (`MOCK_GRANITE=1`), so it calls no model and costs nothing to run, and with `DEMO=1` it starts with the sample logs loaded and no disk, so nothing a visitor uploads is kept past a restart. A free service sleeps when idle and resets when it wakes. There are no accounts, so treat it as a shared demo, not private storage.

## Develop

```bash
python -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
MOCK_GRANITE=1 .venv/bin/uvicorn backend.main:app --port 8000

cd frontend && npm ci && npm run dev    # second terminal
```

To use real Granite, install `requirements-granite.txt`, copy `.env.example` to `.env`, fill in
the watsonx values and set `MOCK_GRANITE=0`.

```bash
.venv/bin/pytest && .venv/bin/ruff check .
cd frontend && npm test && npm run lint
```

## Design notes

The main decision was what the program is not allowed to guess. A wrong history in a reply to a
buyer is worse than no answer, so the model only suggests what a column means, a person confirms
it, and any row that can't be read is held with its reason instead of filled in. Every fact on a
screen carries the file and row it came from, which is also the thing to show in a demo.

The records are in SQLite. Postgres was the other option, but it adds a server that a single-shop
tool doesn't need. Saved layouts, settings and each file's status are small JSON files next to the
database.

What I would do next: accounts so separate shops don't share one list of files, several shops on
one server, and a live feed from the machines instead of uploaded spreadsheets.

## Known limits

- There are no accounts. Everyone using the same server sees the same files.
- Uploads are limited to 5 MB.
- In a downloaded CSV, a cell that starts like a formula gets a leading apostrophe so a
  spreadsheet shows it as text. The original file is always available unchanged.

## License

[MIT](LICENSE)
