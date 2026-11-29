from datetime import date
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from labtracker import api, charts, db, flowsheet, results_file
from labtracker.deps import demo_mode, get_conn, no_demo
from labtracker.imports import (
    MAX_EXPORT_BYTES,
    UploadRejected,
    is_record_export,
    read_upload,
    store_export,
    store_pending,
    store_results_file,
)
from labtracker.readers.scan import TEXT_RESULTS, readable
from labtracker.review import flag_word, review_rows, scan_rows

HERE = Path(__file__).parent

app = FastAPI(
    title="labtracker",
    summary="Lab results from PDF reports, kept over time.",
    version="0.1.0",
)
app.include_router(api.router)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")


def long_date(d: date | None) -> str:
    return f"{d:%b} {d.day}, {d.year}" if d else "no date"


templates.env.filters["long_date"] = long_date
templates.env.globals.update(
    flag_word=flag_word,
    short_date=flowsheet.short_date,
    cell_title=flowsheet.cell_title,
    sparkline=charts.sparkline,
    range_bar=charts.range_bar,
    detail_chart=charts.detail_chart,
    noted=charts.noted,
    change=flowsheet.change,
    previous_index=flowsheet.previous_index,
)


def render(request: Request, name: str, status_code: int = 200, **context) -> HTMLResponse:
    context["demo"] = demo_mode()
    return templates.TemplateResponse(request, name, context, status_code=status_code)


def see_other(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def results(
    request: Request, show: str = "all", panel: str = "", q: str = "", conn=Depends(get_conn)
):
    fs = flowsheet.build(conn)
    if fs is None:
        return render(request, "empty.html", active="results")
    return render(
        request, "results.html", active="results",
        fs=fs, panels=fs.panels(show, panel, q), show=show, panel=panel, q=q,
    )


@app.get("/reports", response_class=HTMLResponse, include_in_schema=False)
def reports(request: Request, conn=Depends(get_conn)):
    saved = db.list_reports(conn)
    if not saved:
        return render(request, "empty.html", active="reports")
    return render(request, "reports.html", active="reports", reports=saved)


@app.get("/tests/{key:path}", response_class=HTMLResponse, include_in_schema=False)
def test_detail(request: Request, key: str, conn=Depends(get_conn)):
    fs = flowsheet.build(conn)
    row = flowsheet.find_row(fs, key) if fs else None
    if fs is None or row is None:
        return render(request, "not_found.html", status_code=404, active="results", what="test")
    readings = [i for i in range(len(fs.columns) - 1, -1, -1) if row.cells[i] is not None]
    return render(request, "detail.html", active="results", fs=fs, row=row, readings=readings)


@app.get("/reports/{report_id}", response_class=HTMLResponse, include_in_schema=False)
def report_view(request: Request, report_id: int, conn=Depends(get_conn)):
    return _report_page(request, report_id, conn)


def _report_page(request: Request, report_id: int, conn: db.Conn, note_error: str | None = None,
                 status_code: int = 200):
    report = db.get_report(conn, report_id)
    if report is None or report.status != "saved":
        return render(request, "not_found.html", status_code=404, active="reports", what="report")
    fs = flowsheet.build(conn)
    assert fs is not None  # there is at least this saved report
    col = next(i for i, c in enumerate(fs.columns) if c.report_id == report_id)
    groups: list[tuple[str, list]] = []
    left_out = []
    for r in db.report_results(conn, report_id):
        if not r.confirmed:
            left_out += [r.test] if r.source == "ocr" else []
            continue
        row = flowsheet.find_row(fs, r.loinc or r.test)
        assert row is not None  # every confirmed result of a saved report has a row
        if not groups or groups[-1][0] != (r.panel or "Other tests"):
            groups.append((r.panel or "Other tests", []))
        groups[-1][1].append((row, row.cells[col], r))
    return render(
        request, "report.html", status_code, active="reports", report=report, groups=groups, col=col,
        note_error=note_error, note_max=db.NOTE_MAX,
        left_out=left_out, date_strip=db.date_strip(conn, report_id),
        skipped=db.skipped_tables(conn, report_id),
        not_reported=db.not_reported(conn, report_id),
        prev=fs.columns[col - 1] if col > 0 else None,
        next=fs.columns[col + 1] if col + 1 < len(fs.columns) else None,
    )


@app.post("/reports/{report_id}/note", include_in_schema=False, dependencies=[Depends(no_demo)])
async def report_note(request: Request, report_id: int, conn=Depends(get_conn)):
    """Write the note for the day a report was collected. Saved empty, the note is removed."""
    report = db.get_report(conn, report_id)
    if report is None or report.status != "saved" or report.collected_on is None:
        return render(request, "not_found.html", status_code=404, active="reports", what="report")
    text = (await request.form()).get("note")
    try:
        db.set_note(conn, report.collected_on, text if isinstance(text, str) else "")
    except ValueError as e:
        return _report_page(request, report_id, conn, note_error=str(e), status_code=400)
    conn.commit()
    return see_other(f"/reports/{report_id}")


@app.get("/strips/{strip_id}.png", include_in_schema=False)
def strip_image(strip_id: int, conn=Depends(get_conn)):
    """The printed line a scanned row was read from."""
    png = db.strip_png(conn, strip_id)
    if png is None:
        return Response(status_code=404)
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


@app.get(
    "/import",
    response_class=HTMLResponse, include_in_schema=False,
    dependencies=[Depends(no_demo)],
)
def import_form(request: Request):
    return render(request, "empty.html", active="reports", upload_only=True)


@app.post(
    "/import",
    response_class=HTMLResponse, include_in_schema=False,
    dependencies=[Depends(no_demo)],
)
async def import_upload(request: Request, file: UploadFile, conn=Depends(get_conn)):
    data = await file.read(MAX_EXPORT_BYTES + 1)

    def fail(message: str):
        return render(
            request, "empty.html", status_code=400,
            active="reports", upload_only=True, error=message,
        )

    # A .csv is meant as a results file even when its first line isn't right, so say what is wrong.
    named_csv = (file.filename or "").lower().endswith((".csv", ".tsv")) and not data.startswith(b"%PDF")
    by_hand = results_file.detects(data) or named_csv
    if by_hand or is_record_export(data):
        try:
            outcome = store_results_file(conn, data) if by_hand else store_export(conn, data)
        except UploadRejected as e:
            conn.rollback()
            return fail(e.message)
        conn.commit()
        if by_hand and outcome.days == 1 and (outcome.new or outcome.waiting):
            # One draw: there is nothing to list, so go straight to checking it.
            return see_other(f"/import/{(outcome.new + outcome.waiting)[0]}")
        return render(
            request, "export_summary.html", active="reports", outcome=outcome, by_hand=by_hand,
            pending={r.id: r for r in db.pending_reports(conn)},
        )
    try:
        report = read_upload(data)
    except UploadRejected as e:
        return fail(e.message)
    try:
        report_id = store_pending(conn, report, data)
    except db.DuplicateReport as dup:
        if dup.status == "pending":
            return see_other(f"/import/{dup.report_id}")
        return fail("This PDF is already saved.")
    conn.commit()
    return see_other(f"/import/{report_id}")


@app.get(
    "/import/{report_id}",
    response_class=HTMLResponse, include_in_schema=False,
    dependencies=[Depends(no_demo)],
)
def import_review(
    request: Request, report_id: int, nothing_ticked: bool = False, date_unticked: bool = False,
    unreadable: int | None = None, conn=Depends(get_conn),
):
    report = db.get_report(conn, report_id)
    if report is None or report.status != "pending":
        return see_other("/reports")
    results = db.report_results(conn, report_id)
    units = db.previous_units(conn, report.collected_on, exclude_report=report_id)
    skipped = db.skipped_tables(conn, report_id)
    context: dict[str, Any] = dict(
        active="reports", report=report, skipped=skipped,
        not_reported=db.not_reported(conn, report_id), nothing_ticked=nothing_ticked,
    )
    if any(r.source == "ocr" for r in results):
        # A scan: every row is checked against its printed line, in printed order.
        rows = scan_rows(results, units)
        return render(
            request, "import_scan.html", rows=rows, **context,
            look_count=sum(1 for r in results if r.ocr_check),
            date_strip=db.date_strip(conn, report_id), date_unticked=date_unticked,
            unreadable=next((r.result.test for r in rows if r.result.id == unreadable), None),
            text_results=" ".join(sorted(TEXT_RESULTS)),
        )
    rows = review_rows(results, units, db.known_units(conn))
    return render(
        request, "import_review.html", rows=rows, **context,
        issue_count=sum(1 for r in rows if r.issues) + len(skipped),
        others_pending=[r for r in db.pending_reports(conn) if r.id != report_id],
    )


def _next_review(conn: db.Conn) -> str | None:
    """The review page of the next import waiting, as after uploading a record export."""
    waiting = db.pending_reports(conn)
    return f"/import/{waiting[0].id}" if waiting else None


@app.post("/import/{report_id}/save", include_in_schema=False, dependencies=[Depends(no_demo)])
async def import_save(request: Request, report_id: int, conn=Depends(get_conn)):
    # Values read from a scan count only if the person ticked them as checked.
    form = await request.form()
    read = {r.id: r for r in db.report_results(conn, report_id)}

    def field(name: str) -> str | None:
        value = form.get(name)
        return value.strip() if isinstance(value, str) else None

    checked: dict[int, str] = {}
    ranges: dict[int, str] = {}
    for key in form.getlist("confirm"):
        if isinstance(key, str) and key.isdigit() and int(key) in read:
            r = read[int(key)]
            checked[r.id] = field(f"value_{key}") or ""
            corrected = field(f"range_{key}")
            if corrected is not None:
                ranges[r.id] = corrected
    review = f"/import/{report_id}"
    scanned = any(r.source == "ocr" for r in read.values())
    if scanned and not checked:
        # A scan with nothing ticked would save an empty report.
        return see_other(f"{review}?nothing_ticked=1")
    if scanned:
        # The collection date places the report in time, so it is checked like a value.
        collected = _iso_date(field("collected"))
        if field("confirm_date") is None or collected is None:
            return see_other(f"{review}?date_unticked=1")
        unreadable = next((i for i, v in checked.items() if not readable(v)), None)
        if unreadable is not None:
            return see_other(f"{review}?unreadable={unreadable}")
        db.set_collected(conn, report_id, collected)
    db.confirm_ocr(conn, report_id, checked, ranges)
    if db.mark_saved(conn, report_id):
        conn.commit()
        return see_other(_next_review(conn) or f"/reports/{report_id}")
    return see_other("/reports")


def _iso_date(text: str | None) -> date | None:
    try:
        return date.fromisoformat(text) if text else None
    except ValueError:
        return None


@app.post("/import/{report_id}/discard", include_in_schema=False, dependencies=[Depends(no_demo)])
def import_discard(report_id: int, conn=Depends(get_conn)):
    report = db.get_report(conn, report_id)
    if report is not None and report.status == "pending":
        db.delete_report(conn, report_id)
        conn.commit()
    return see_other(_next_review(conn) or "/")
