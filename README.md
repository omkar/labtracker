# labtracker

Reads lab report PDFs, keeps every result over time, and flags values
outside the reference range. It runs on your own machine: a rule-based
parser reads the reports, and nothing is sent to an AI service.

<p align="center">
  <a href="docs/media/walkthrough.mp4"><img src="docs/media/walkthrough.webp" width="900" alt="Importing a lab report PDF, checking the rows it read, adding a note, the results grid and a trend chart, then checking a scanned report against the lines it was read from"></a>
</p>

Importing a report, checking it before it is saved, then the results grid
and one test's trend. After that, a scanned report from 2011, checked row
by row against the lines it was read from. Recorded from the app running
locally. Every result shown is made up.
[Watch the full-quality video](docs/media/walkthrough.mp4).

## What it does

- **Every result in one grid.** One row per test, one column per draw,
  out-of-range values marked, and a trend chart for each test against the
  lab's own range.
- **Reads the report for you.** One reader per layout: Quest, LabCorp,
  Boston Heart and Berkeley HeartLab reports, the health record export a
  patient portal gives (MyChart's zip), and a CSV for a draw written out
  by hand.
- **You check before it counts.** Every row is listed for review, and
  nothing is saved until you press Save. Rows that need a look come first,
  such as a value outside the printed range that the lab didn't flag.
- **Scans are checked line by line.** A fax or scan is read with OCR in
  several passes. Each row sits next to a strip of the printed line it was
  read from, so a misread digit is easy to spot. Only the rows you tick are
  saved.
- **Stored as printed.** Values, units and ranges are kept exactly as the
  lab printed them. A range is never invented and a test code is never
  guessed.
- **Notes on a draw.** One line about what was going on that day shows on
  the report, in the grid and on each trend chart.

[How it works](docs/how-it-works.md) has the detail on each reader, OCR,
units and storage. There is also a [JSON API](docs/api.md).

## Run it

It needs Python 3.11 or later, Postgres, and Tesseract for scans.

```
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
sudo apt-get install tesseract-ocr   # or: brew install tesseract

export DATABASE_URL=postgresql://localhost/labtracker
python -m labtracker.db               # create the tables
uvicorn labtracker.app:app --reload
```

Then open http://127.0.0.1:8000 and import a PDF. There is no sign-in yet,
so run it on your own machine only.

To check a change, run what CI runs: `ruff check .`, `mypy` and `pytest`.
The storage tests need `TEST_DATABASE_URL` pointing at a throwaway
database.

To try it with made-up data, load the sample history into an empty
database and run it read-only:

```
export DATABASE_URL=postgresql://localhost/labtracker_demo
python -m labtracker.demo
LABTRACKER_DEMO=1 uvicorn labtracker.app:app
```

## Your own reports stay local

Real reports go in `private/`, which is git-ignored along with every PDF
outside `tests/fixtures/`. The fixture reports are made up: each copies the
layout of a real report but none of its data or branding.
`tests/test_privacy.py` fails the build if a PDF is committed anywhere
else, or if any file contains a word from a private blocklist (a name, a
date of birth).

## How it's built

Python, FastAPI, pdfplumber, Tesseract and Postgres, with pages rendered
on the server. Most of the code was written with a coding agent, in small
PRs that each come with their tests. [AGENTS.md](AGENTS.md) has the rules
the agent works under.

CI runs Ruff, mypy and pytest on every push, and fails if coverage drops
below 90%. Some checks are there to catch mistakes an agent can make
without noticing:

- The LOINC code map has a check digit test, so a code that is one digit
  off fails the build instead of mapping a result to the wrong test.
- Ruff checks against Python 3.11, the oldest version supported, which
  caught syntax that only runs on 3.12.
- The privacy test above, so a real report or a name can't be committed by
  accident.

## License

[PolyForm Noncommercial 1.0.0](LICENSE.md). You can read, run, change and
share the code for any noncommercial purpose (personal use, study,
research, a hobby project). Using it to make money, such as selling it or
running it as a paid service, needs a separate license from the author.
