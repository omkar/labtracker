# labtracker

Reads lab report PDFs, keeps each result over time, and flags values
outside the reference range.

Status: early. The PDF parser reads the Quest patient report, Quest
results printed from a records portal, the Boston Heart report, and
scans of older Quest, LabCorp and Berkeley HeartLab reports. It also reads the lab results in a
health record export (the zip MyChart gives for "Download health summary",
such as Kaiser Permanente's), one visit day at a time, and results written
out by hand in a CSV file, for a draw with no report to read. Reports and results are stored in Postgres. The web pages are
being built screen by screen.

## How it works

The parser is rule-based, with one reader per layout in
`src/labtracker/readers/`. To support another lab, add a reader there.

Rows printed with a note instead of a result ("SEE NOTE:", "NOT
APPLICABLE", or "IN PROGRESS" for a test still running when the report was
issued) are kept as notes, not values. Censored values such as "<10"
keep the number and the comparator. Boston Heart grades results in tiers
(Optimal / Borderline / Increased Risk); each tier is kept as a zone. Its
Cholesterol Balance markers (lathosterol and the other sterols) are drawn
as a bar in three parts: the parts are kept as zones, the zone a value is in
is the part the report fills in, and each marker's absolute value is a
result of its own.

The Quest patient report reader uses pdfplumber to read words and their
positions, finds each panel's "Analyte / Value" table, and pulls out the
test name, value, unit and reference range. A value is flagged when the lab
prints it in red, or when it falls outside the range printed next to it.

If a report has a table the parser can't read (a different column layout,
or a header with no result rows under it), the table is listed on the
import review and the report page instead of being dropped silently.

Scanned reports (a fax or a scan, with no text in the PDF) are read with
Tesseract OCR. A page scanned askew is measured for its tilt, and the
words OCR finds are placed where they would be on the page straightened,
so a value stays on its row across a wide table. A shaded row, which a fax
prints as a field of dots, has the dots cleaned away before it is read.
Each page is read in three passes from different
renderings, and a row is marked when the passes disagree, when the value
isn't a number, or when it sits in the wrong column for its range. When
the first pass's reading can't be right (a value that isn't a number, a
test name that isn't a known test, a range that lost its "<", a value or
range that puts the value in the wrong column: a platelet count of 475
under In Range for 140-400) and another pass read it cleanly, that reading
is used instead, and the row still says what the first pass read. So is a
value both other passes read alike, unless it would sit in the wrong
column. A value read with a digit more or less is never taken. A unit OCR garbled a little ("mg/d", "g/d.",
"(cale)") is taken as the known unit it is close to. One too far from any,
or read with another first letter ("ng/dl." could be mg/dL or g/dL), is
kept as read, and the row says so. The collection date is the one most passes
read. OCR can misread a digit and still look right, so every value from a scan starts
unconfirmed. The check screen shows each row in printed order, next to a
strip of the line it was read from, cut from the scan. You check the
collection date and each row against its strip, correct the value or range
if needed, and tick it. A value that isn't a number can't be ticked until
it is fixed. Only ticked rows are saved; the report then says which rows
were left out, and keeps each saved row's strip. A scanned draw is marked
"scan" in the results grid and "scanned copy" in each test's history.

A Berkeley HeartLab report prints its results in ruled grids. Each value
sits in the column of its category (Normal, Intermediate or At Risk; or
Normal or Abnormal), in a cell shaded light gray, or dark gray with the
value in white. OCR reads such a grid poorly over the whole page, so the
grid's rules are found in the scan (`src/labtracker/grid.py`) and each
cell is cleaned of its shading and read on its own, in four passes, with
the cells of numbers read as digits only. The category is kept as the
result's zone, and At Risk or Abnormal as its flag. A column header OCR
can't read is known by its place in the grid. The Last Visit column (the
previous report's value) is not read as a result, and the rows the lipid
subclass page repeats from the first page are kept once.

A draw with no report to read (the PDF is lost, or it is a one-off layout
not worth a reader) can come in as a results file: a CSV with one result
per line, written out by hand (`src/labtracker/results_file.py`).

```
date,test,value,unit,range,flag,panel
2025-04-09,Sodium,138,mmol/L,136 - 144,,Chemistry
2025-04-09,Vitamin D,24.5,ng/mL,30 - 100,L,Chemistry
2005-09-13,Glucose,88,mg/dL,,,
```

The first line names the columns; only date, test and value are needed.
Each date becomes its own import, checked like a report before it is
saved. Nothing is filled in that the file doesn't say: a line with no
range is never flagged (unless the file gives the lab's own flag), and a
line with no unit is listed on the check screen when the test's other
readings have one. A line with no panel joins the panel its test already
has. The draw is marked "by hand" in the results grid and "entered by
hand" on its report and in each test's history, so it can be told apart
from a lab's own report. The same draw uploaded again is skipped.

Test names are mapped to LOINC codes where we know them
(`src/labtracker/loinc.py`), so the data can move to FHIR later.

Each test's row shows one unit, the one on its latest report. A reading
printed in another spelling of that unit (x10E3/uL and Thousand/uL; IU/L
and U/L for ALT, AST and ALP; uIU/mL and µU/mL for insulin) joins the row
as it is. A reading printed in
another unit joins it only by an exact power of ten from a fixed table
(`src/labtracker/units.py`): CRP in mg/dL and mg/L, and absolute white
cell counts in x10E3/uL and cells/uL. The value, unit and range stay
stored as printed, and the flag is decided on the printed value against
the printed range. The converted value is marked, shown with what was
printed, and used for display and the trend only. Nothing converts across
methods (hs-CRP is not CRP) or by a molecule's mass (Lp(a) in nmol/L and
mg/dL stay apart), and a unit change that isn't in the table is still
listed on the import review.

## Run it

```
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
sudo apt-get install tesseract-ocr   # or: brew install tesseract
ruff check .
mypy
pytest
```

CI runs the same three, and fails if test coverage drops below 90%.

## Storage

Reports and results live in Postgres. Point `DATABASE_URL` at a database
and create the tables:

```
export DATABASE_URL=postgresql://localhost/labtracker
python -m labtracker.db
```

Each result keeps the value and range exactly as printed, the lab's own
flag, and our check against the printed range, in separate columns. The
same PDF can't be saved twice (it's matched by file hash).

A draw can carry a note: one line about the day it was collected ("4 weeks
on Repatha"), written on the report's page. The note belongs to the
collection date, so reports collected the same day share it, and it stays
if a report is deleted and imported again. It shows on the report, in the
reports list, and as a "note" mark over that date's column in the results
grid. A test's trend chart marks each draw that has a note with a dotted
line and a number, and lists the notes by number under the chart; marks too
close to number apart share one ("2–4").

The storage tests need a throwaway database. They are skipped unless
`TEST_DATABASE_URL` is set; CI runs them against a Postgres container.
Don't point it at a database that holds real results.

## Web app

To run it:

```
uvicorn labtracker.app:app --reload
```

Then open http://127.0.0.1:8000 and import a PDF. The rows it reads are
shown for review first; nothing counts until you press Save. Rows that
need a look (no LOINC code, a unit that changed since the last report, a
value outside the printed range that the lab didn't flag) are listed at
the top. Pages are rendered on the server with
Jinja templates (`src/labtracker/templates/`) and one stylesheet
(`src/labtracker/static/app.css`). They load nothing from other hosts.

To parse a report:

```
python -m labtracker private/my-report.pdf
```

## JSON API

The same data is available as JSON under `/api/v1`, for scripts or another
front end. With the app running, http://127.0.0.1:8000/docs lists every
endpoint and its response shape, generated from the Pydantic models in
`src/labtracker/api.py`. The raw spec is at `/openapi.json`.

| Method and path | What it does |
| --- | --- |
| `GET /api/v1/reports` | Saved reports, newest first |
| `GET /api/v1/reports/{id}` | One saved report |
| `GET /api/v1/notes` | Every note, oldest first, by collection date |
| `PUT /api/v1/reports/{id}/note` | Write the note for the day it was collected: `{"note": "..."}`, one line, up to 200 characters |
| `DELETE /api/v1/reports/{id}/note` | Remove that note |
| `GET /api/v1/reports/{id}/results` | Every row read from it, plus tests printed with no result and tables that couldn't be read |
| `GET /api/v1/tests` | Every test, with its latest reading |
| `GET /api/v1/tests/{key}` | One test's readings, oldest first, with the change between them |
| `GET /api/v1/flags` | Results outside range on the latest report |
| `POST /api/v1/imports` | Upload a PDF; returns a pending import (201) |
| `POST /api/v1/results-files` | Upload a results file (a CSV of results written out by hand: date, test, value, and optionally unit, range, flag and panel); returns one pending import per new date (201), its results marked `manual`. A line that is wrong is named in the 400 |
| `POST /api/v1/record-exports` | Upload a health record export (the zip as it came, or one C-CDA XML file); returns one pending import per new visit day (201). Results already stored are skipped |
| `GET /api/v1/imports/{id}` | A pending import |
| `GET /api/v1/imports/{id}/results` | Its rows for review, the ones that need a look first |
| `POST /api/v1/imports/{id}/save` | Save it, so it counts. For a scan, send `{"confirm": {"<result id>": "<value as checked>"}}`; only those rows are saved. `ranges` corrects a misread range the same way, and `collected` the date |
| `DELETE /api/v1/imports/{id}` | Discard it |

A test's key is its LOINC code, or its printed name when it has none.
Each result keeps the value as printed (`"<10"`) next to its number (`10`)
and comparator (`"<"`), the range printed on its own report, and, for labs
that grade in tiers, the tiers and which one the value falls in. The change
between readings is left out when either value is censored.

Uploads are checked the same way as on the import page, with the same
messages: 400 for a file that isn't a readable PDF with results, 413 over
20 MB, and 409 for a PDF that's already stored, with a `Location` header
pointing at it. Errors are `{"detail": "..."}`. The import endpoints and
the two that write a note don't exist in demo mode.

There is no sign-in yet. Run it on your own machine only.


`LABTRACKER_DEMO=1` runs the app read-only: import is removed and a line
above the app bar says every result is made up. Load the made-up history
(`src/labtracker/sample_data.py`) into an empty database first:

```
export DATABASE_URL=postgresql://localhost/labtracker_demo
python -m labtracker.demo
LABTRACKER_DEMO=1 uvicorn labtracker.app:app
```

The loader refuses to run against a database that holds anything other
than the sample reports. The demo is not deployed anywhere yet.

## Your own reports stay local

Put real reports in `private/`. That folder is git-ignored, and so is every
PDF outside `tests/fixtures/`. The fixture reports in `tests/fixtures/` are
made up: each copies the layout of a real report but none of its data or
branding. Regenerate them with the `make_*.py` scripts next to them.

`tests/test_privacy.py` fails if a PDF is committed outside
`tests/fixtures/`, or if any committed file contains a word from your
blocklist. Put the blocklist (your name, date of birth, address, account
numbers, one per line) in `private/blocklist.txt`. CI reads the same list
from the `PRIVACY_BLOCKLIST` repository secret. The check only reports
which file matched, never the word.

## How it's built

Most of the code was written with a coding agent, in small PRs that each
come with their tests. `AGENTS.md` has the rules the agent works under:
stay out of `private/`, keep names and IDs out of tests (results in tests
are made up, and real PDFs never go in), never guess a range or a LOINC code, and run
lint, types and tests before pushing.

The checks in CI are there to catch the mistakes an agent is likely to
make without noticing:

- The LOINC map has a check digit test, so a code that is one digit off
  fails the build instead of quietly mapping a result to the wrong test.
- Ruff checks against Python 3.11, the oldest version supported. It caught
  an f-string that reused its own quote character inside the braces. That
  runs on 3.12, which CI uses, but is a syntax error on 3.11.
- mypy checks `src/`. Turning it on surfaced places where a value could be
  missing (no saved reports, a test with no reading) that the code relied
  on without saying so.
- The privacy test above, so an agent can't commit a real report or a
  name by accident.

## Stack

Python, FastAPI, pdfplumber, pytest. Postgres (Neon) for storage.
Ruff and mypy for lint and types. GitHub Actions runs all of it on every
push.

## License

[PolyForm Noncommercial 1.0.0](LICENSE.md). You can read, run, change and
share the code for any noncommercial purpose (personal use, study,
research, a hobby project). Using it to make money, such as selling it or
running it as a paid service, needs a separate license from the author.
