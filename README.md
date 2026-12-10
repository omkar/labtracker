# labtracker

Reads lab report PDFs, keeps every result over time, and flags values
outside the reference range. It runs on your own machine: a rule-based
parser reads the reports, and nothing is sent to an AI service.

https://github.com/user-attachments/assets/0432ca28-b562-472f-8d81-6cc71bd2434b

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

More detail: [How it works](docs/how-it-works.md) · [JSON API](docs/api.md)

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

To try it with sample data instead, the quickest way is Docker:

```
docker compose -f compose.staging.yaml up --build --wait
```

Then open http://localhost:8001. That builds the image, starts the app
with its own Postgres, loads the made-up history and runs read-only.
`compose.prod.yaml` is the same stack on port 8002.

Or without Docker:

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
below 90%. It also builds the container image and checks that it starts
and serves the sample data. The `Jenkinsfile` runs the same checks on
Jenkins, builds the image, scans the image and the locked dependencies
for known vulnerabilities, and publishes the image from `main`. It then
starts staging on that image and runs a smoke test, waits for a person
to approve, and starts production on the same image. If production does
not come up healthy it goes back to the image it had. The `Jenkinsfile`
is a few lines: the steps are a shared library in
[ci-platform](https://github.com/omkar/ci-platform), which also defines
that Jenkins as code. [Jenkins next to GitHub
Actions](docs/jenkins-vs-actions.md) sets the two side by side.

Some checks are there to catch mistakes an agent can make without
noticing:

- The LOINC code map has a check digit test, so a code that is one digit
  off fails the build instead of mapping a result to the wrong test.
- Ruff checks against Python 3.11, the oldest version supported, which
  caught syntax that only runs on 3.12.

## License

[PolyForm Noncommercial 1.0.0](LICENSE.md). You can read, run, change and
share the code for any noncommercial purpose (personal use, study,
research, a hobby project). Using it to make money, such as selling it or
running it as a paid service, needs a separate license from the author.
