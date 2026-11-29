# JSON API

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
