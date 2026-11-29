"""JSON API, version 1. Everything under /api/v1.

The HTML pages and this API read the same storage. Response shapes are
Pydantic models, so the OpenAPI spec at /openapi.json (and the docs page
at /docs) describe exactly what each endpoint returns.
"""

from datetime import date, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Response, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field, field_validator

from labtracker import db, flowsheet, results_file
from labtracker.deps import get_conn, no_demo
from labtracker.imports import (
    MAX_EXPORT_BYTES,
    MAX_UPLOAD_BYTES,
    UploadRejected,
    read_upload,
    store_export,
    store_pending,
    store_results_file,
)
from labtracker.review import flag_letter, review_rows

router = APIRouter(prefix="/api/v1")


class Error(BaseModel):
    detail: str = Field(description="What went wrong, in a sentence that is safe to show.")


class ReportOut(BaseModel):
    """One lab report. Saved reports count; pending ones are waiting for review."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    collected_on: date | None = Field(description="Collection date printed on the report.")
    page_count: int | None
    status: Literal["pending", "saved"]
    imported_at: datetime
    result_count: int
    flagged_count: int = Field(
        description="Confirmed results the lab flagged or that fall outside the printed range."
    )
    scanned: bool = Field(default=False, description="Read from a scanned copy, with OCR.")
    by_hand: bool = Field(
        default=False,
        description="Written out by hand in a results file, not read from a lab's report.",
    )
    left_out: int = Field(
        default=0,
        description="For a scan: rows read that weren't confirmed when it was saved, so left out.",
    )
    note: str | None = Field(
        default=None,
        description="What the person wrote about the day it was collected. Reports "
        "collected the same day share it.",
    )


class Zone(BaseModel):
    """One tier of a graded range, e.g. Optimal / Borderline / Increased Risk."""

    label: str
    level: Literal["in", "borderline", "out"] | None = Field(
        description="How the tier reads: in range, borderline, or out. Null for a neutral tier."
    )
    range: str | None = Field(description="The tier's range as printed, if any.")


Flag = Literal["H", "L", "A"]


class ResultOut(BaseModel):
    """One result as printed on one report."""

    id: int
    report_id: int
    position: int = Field(description="Order on the report, from 0.")
    page: int | None
    panel: str | None
    test: str = Field(description="Test name as printed.")
    loinc: str | None
    value: str = Field(description='Value as printed, e.g. "92", "<10" or "NEGATIVE".')
    value_num: float | None = Field(description='The number in the value. 10 for "<10".')
    value_cmp: Literal["<", "<=", ">", ">="] | None = Field(
        description='Set when the value is censored: "<" for "<10".'
    )
    unit: str | None
    ref_range: str | None = Field(description="Reference range as printed on this report.")
    ref_zones: list[Zone] | None = Field(description="Tiers, for labs that grade in tiers.")
    zone: str | None = Field(description="Label of the tier the value falls in.")
    lab_flag: str | None = Field(description='What the lab printed: H, L, HH, LL, or "out".')
    computed_flag: Flag | None = Field(description="Our own check against the printed range.")
    flag: Flag | None = Field(description="One flag for display: ours if set, else the lab's.")
    source: Literal["parser", "claude", "ocr", "manual"] = Field(
        description='"ocr" when read from a scanned page; it counts once confirmed. '
        '"manual" when written out by hand in a results file.'
    )
    confirmed: bool
    ocr_check: str | None = Field(
        default=None, description="For a value read from a scan: why it may be misread."
    )
    strip_url: str | None = Field(
        default=None,
        description="For a value read from a scan: a picture of the line it was read from (PNG).",
    )

    @classmethod
    def of(cls, r: db.StoredResult) -> "ResultOut":
        return cls(
            id=r.id, report_id=r.report_id, position=r.position, page=r.page,
            panel=r.panel, test=r.test, loinc=r.loinc, value=r.value,
            value_num=float(r.value_num) if r.value_num is not None else None,
            value_cmp=r.value_cmp,  # type: ignore[arg-type]  # checked by the schema
            unit=r.unit, ref_range=r.ref_range,
            ref_zones=[Zone(**z) for z in r.ref_zones] if r.ref_zones is not None else None,
            zone=r.zone, lab_flag=r.lab_flag,
            computed_flag=r.computed_flag,  # type: ignore[arg-type]
            flag=flag_letter(r),  # type: ignore[arg-type]
            source=r.source,  # type: ignore[arg-type]
            confirmed=r.confirmed, ocr_check=r.ocr_check,
            strip_url=f"/strips/{r.strip_id}.png" if r.strip_id else None,
        )


class NotReportedOut(BaseModel):
    """A test printed with no result, such as "SEE NOTE:"."""

    model_config = ConfigDict(from_attributes=True)

    page: int | None
    panel: str | None
    test: str
    text: str = Field(description="What the lab printed in place of a value.")


class SkippedTableOut(BaseModel):
    """A table on the report the parser saw but couldn't read."""

    model_config = ConfigDict(from_attributes=True)

    page: int
    heading: str | None
    header: str = Field(description="The table's column header line, as printed.")


class _Contents(BaseModel):
    report: ReportOut
    not_reported: list[NotReportedOut] = Field(description="Tests printed with no result.")
    skipped_tables: list[SkippedTableOut] = Field(description="Tables that couldn't be read.")


class ReportContents(_Contents):
    results: list[ResultOut]


class Issue(BaseModel):
    label: str
    detail: str


class ReviewResult(ResultOut):
    issues: list[Issue] = Field(description="Why this row needs a look before saving.")


class ImportContents(_Contents):
    results: list[ReviewResult] = Field(description="Rows that need a look come first.")


class Reading(ResultOut):
    """A result with the date of the report it came from."""

    collected_on: date | None
    change: float | None = Field(
        description="Change from the previous reading, to the precision printed. "
        "Null for the first reading, or when either value is censored or not a number."
    )


class TestSummary(BaseModel):
    key: str = Field(description="LOINC code, or the printed name when there is none.")
    name: str = Field(description="Name as printed on the newest report with this test.")
    loinc: str | None
    panel: str | None
    reading_count: int
    latest: Reading
    range_changed_on: date | None = Field(
        description="When the latest printed range first appeared, if it changed."
    )


class TestDetail(TestSummary):
    readings: list[Reading] = Field(description="Oldest first.")


class Flags(BaseModel):
    """Results outside range on the latest saved report."""

    report: ReportOut | None = Field(description="The latest saved report; null if none.")
    results: list[ResultOut]


NOT_FOUND: dict[int | str, dict[str, Any]] = {404: {"model": Error}}


def _places(value: str) -> int:
    return len(value.split(".", 1)[1]) if "." in value else 0


def _readings(rows: list[tuple[date | None, db.StoredResult]]) -> list[Reading]:
    out: list[Reading] = []
    prev: db.StoredResult | None = None
    for collected_on, r in rows:
        change = None
        if (
            prev is not None
            and prev.value_num is not None and r.value_num is not None
            and not prev.value_cmp and not r.value_cmp
        ):
            places = max(_places(prev.value), _places(r.value))
            change = round(float(r.value_num - prev.value_num), places)
        out.append(Reading(**ResultOut.of(r).model_dump(), collected_on=collected_on, change=change))
        prev = r
    return out


def _contents(conn: db.Conn, report: db.StoredReport) -> dict[str, Any]:
    return {
        "report": ReportOut.model_validate(report),
        "not_reported": [NotReportedOut.model_validate(n) for n in db.not_reported(conn, report.id)],
        "skipped_tables": [
            SkippedTableOut.model_validate(t) for t in db.skipped_tables(conn, report.id)
        ],
    }


def _saved_report(conn: db.Conn, report_id: int) -> db.StoredReport:
    report = db.get_report(conn, report_id)
    if report is None or report.status != "saved":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No saved report with that id.")
    return report


def _pending_report(conn: db.Conn, report_id: int) -> db.StoredReport:
    report = db.get_report(conn, report_id)
    if report is None or report.status != "pending":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No import waiting for review with that id.")
    return report


# Reports


@router.get("/reports", tags=["reports"])
def list_reports(conn: db.Conn = Depends(get_conn)) -> list[ReportOut]:
    """Saved reports, newest first. Imports still under review are left out."""
    return [ReportOut.model_validate(r) for r in db.list_reports(conn)]


@router.get("/reports/{report_id}", tags=["reports"], responses=NOT_FOUND)
def get_report(report_id: int, conn: db.Conn = Depends(get_conn)) -> ReportOut:
    return ReportOut.model_validate(_saved_report(conn, report_id))


@router.get("/reports/{report_id}/results", tags=["reports"], responses=NOT_FOUND)
def get_report_results(report_id: int, conn: db.Conn = Depends(get_conn)) -> ReportContents:
    """Every row read from a saved report, in printed order, plus what wasn't read.

    Unconfirmed rows are included with confirmed set to false; they don't
    count in history or flags.
    """
    report = _saved_report(conn, report_id)
    results = [ResultOut.of(r) for r in db.report_results(conn, report_id)]
    return ReportContents(results=results, **_contents(conn, report))


# Notes: a line about the day a report was collected. Like import, writing
# one doesn't exist in demo mode.


class NoteIn(BaseModel):
    note: str = Field(description=f"One line, up to {db.NOTE_MAX} characters. Line breaks become spaces.")

    @field_validator("note")
    @classmethod
    def _one_line(cls, text: str) -> str:
        note = db.clean_note(text)
        if not note:
            raise ValueError("A note can't be empty. Delete it instead.")
        if len(note) > db.NOTE_MAX:
            raise ValueError(f"A note can be up to {db.NOTE_MAX} characters.")
        return note


class NoteOut(BaseModel):
    """What the person wrote about the day a draw was collected."""

    collected_on: date
    note: str


@router.get("/notes", tags=["reports"])
def list_notes(conn: db.Conn = Depends(get_conn)) -> list[NoteOut]:
    """Every note, oldest first, by collection date: what a trend chart marks."""
    return [NoteOut(collected_on=d, note=text) for d, text in sorted(db.notes(conn).items())]


NOTE_ERRORS: dict[int | str, dict[str, Any]] = {
    **NOT_FOUND,
    409: {"model": Error, "description": "The report has no collection date."},
}


def _dated_report(conn: db.Conn, report_id: int) -> date:
    report = _saved_report(conn, report_id)
    if report.collected_on is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "This report has no collection date, so it can't hold a note."
        )
    return report.collected_on


@router.put(
    "/reports/{report_id}/note", tags=["reports"], responses=NOTE_ERRORS,
    dependencies=[Depends(no_demo)],
)
def set_report_note(report_id: int, body: NoteIn, conn: db.Conn = Depends(get_conn)) -> ReportOut:
    """Write the note for the day this report was collected, replacing any there.

    The note belongs to the collection date, so reports collected the same
    day share it.
    """
    db.set_note(conn, _dated_report(conn, report_id), body.note)
    conn.commit()
    return ReportOut.model_validate(_saved_report(conn, report_id))


@router.delete(
    "/reports/{report_id}/note", tags=["reports"], status_code=status.HTTP_204_NO_CONTENT,
    responses=NOTE_ERRORS, dependencies=[Depends(no_demo)],
)
def delete_report_note(report_id: int, conn: db.Conn = Depends(get_conn)) -> None:
    """Remove the note for the day this report was collected."""
    db.set_note(conn, _dated_report(conn, report_id), "")
    conn.commit()


# Tests and flags


@router.get("/tests", tags=["tests"])
def list_tests(conn: db.Conn = Depends(get_conn)) -> list[TestSummary]:
    """Every test on a saved report, in the order the newest report prints them."""
    fs = flowsheet.build(conn)
    if fs is None:
        return []
    by_key: dict[str, list[tuple[date | None, db.StoredResult]]] = {}
    for collected_on, r in db.saved_results(conn):
        by_key.setdefault(r.loinc or r.test, []).append((collected_on, r))
    out = []
    for row in fs.rows:
        readings = _readings(by_key[row.key])
        out.append(_summary(row, readings))
    return out


def _summary(row: flowsheet.TestRow, readings: list[Reading]) -> TestSummary:
    return TestSummary(
        key=row.key, name=row.name, loinc=row.loinc, panel=row.panel,
        reading_count=len(readings), latest=readings[-1],
        range_changed_on=row.range_changed_on,
    )


@router.get(
    "/tests/{key:path}", tags=["tests"], responses={404: {"model": Error}}
)
def get_test(key: str, conn: db.Conn = Depends(get_conn)) -> TestDetail:
    """One test's history, oldest first. Names with a slash can be sent as they are."""
    fs = flowsheet.build(conn)
    row = flowsheet.find_row(fs, key) if fs else None
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No test with that key.")
    readings = _readings(db.saved_results(conn, key))
    return TestDetail(**_summary(row, readings).model_dump(), readings=readings)


@router.get("/flags", tags=["tests"])
def get_flags(conn: db.Conn = Depends(get_conn)) -> Flags:
    """Results the lab flagged, or that fall outside the printed range, on the latest report."""
    saved = db.list_reports(conn)
    if not saved:
        return Flags(report=None, results=[])
    latest = saved[0]
    results = [
        ResultOut.of(r)
        for r in db.report_results(conn, latest.id)
        if r.confirmed and r.flagged
    ]
    return Flags(report=ReportOut.model_validate(latest), results=results)


# Imports: upload a PDF, check it, then save or discard it.
# Like the import page, these don't exist in demo mode.

imports = APIRouter(prefix="/imports", tags=["imports"], dependencies=[Depends(no_demo)])


@imports.post(
    "",
    status_code=status.HTTP_201_CREATED,
    responses={
        400: {"model": Error, "description": "Not a PDF, unreadable, or no results found."},
        409: {"model": Error, "description": "This PDF is already stored."},
        413: {"model": Error, "description": "Over 20 MB."},
    },
)
async def create_import(
    file: UploadFile, response: Response, conn: db.Conn = Depends(get_conn)
) -> ReportOut:
    """Upload a report PDF. It is parsed and stored as pending until saved."""
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    try:
        report = read_upload(data)
    except UploadRejected as e:
        raise HTTPException(e.status_code, e.message) from None
    try:
        report_id = store_pending(conn, report, data)
    except db.DuplicateReport as dup:
        conn.rollback()
        where = "imports" if dup.status == "pending" else "reports"
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"This PDF is already stored as report {dup.report_id} ({dup.status}).",
            headers={"Location": f"{router.prefix}/{where}/{dup.report_id}"},
        ) from None
    conn.commit()
    response.headers["Location"] = f"{router.prefix}/imports/{report_id}"
    return ReportOut.model_validate(_pending_report(conn, report_id))


@imports.get("/{report_id}", responses=NOT_FOUND)
def get_import(report_id: int, conn: db.Conn = Depends(get_conn)) -> ReportOut:
    """An import waiting for review."""
    return ReportOut.model_validate(_pending_report(conn, report_id))


@imports.get("/{report_id}/results", responses=NOT_FOUND)
def get_import_results(report_id: int, conn: db.Conn = Depends(get_conn)) -> ImportContents:
    """What was read from an import, for review. Rows that need a look come first."""
    report = _pending_report(conn, report_id)
    results = db.report_results(conn, report_id)
    units = db.previous_units(conn, report.collected_on, exclude_report=report_id)
    rows = [
        ReviewResult(
            **ResultOut.of(row.result).model_dump(),
            issues=[Issue(label=i.label, detail=i.detail) for i in row.issues],
        )
        for row in review_rows(results, units, db.known_units(conn))
    ]
    return ImportContents(results=rows, **_contents(conn, report))


class SaveImport(BaseModel):
    confirm: dict[int, str] = Field(
        default_factory=dict,
        description="For a scanned report: result id to the value as checked, which may "
        "correct what OCR read. Only these rows are saved; the other OCR rows stay "
        "unconfirmed and are left out. Blank values and rows not read by OCR are ignored.",
    )
    ranges: dict[int, str] = Field(
        default_factory=dict,
        description="For a scanned report: result id to the range as checked, for a range "
        "OCR misread. A misread range changes the flag. Taken only for rows in confirm; "
        "a blank range means the row has none.",
    )
    collected: date | None = Field(
        default=None,
        description="The collection date as checked, for one the parser misread or missed.",
    )


@imports.post(
    "/{report_id}/save",
    responses={
        404: {"model": Error},
        422: {"model": Error, "description": "A scan with no value confirmed."},
    },
)
def save_import(
    report_id: int, body: SaveImport | None = None, conn: db.Conn = Depends(get_conn)
) -> ReportOut:
    """Save a reviewed import. From then on it counts in history and flags.

    Rows read from a scan count only once confirmed: send them in confirm.
    """
    _pending_report(conn, report_id)
    if body is not None and body.collected is not None:
        db.set_collected(conn, report_id, body.collected)
    if body is not None and body.confirm:
        db.confirm_ocr(conn, report_id, body.confirm, body.ranges)
    results = db.report_results(conn, report_id)
    if results and not any(r.confirmed for r in results):
        conn.rollback()
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Nothing would be saved. This report was read from a scan, so confirm "
            "at least one value in confirm.",
        )
    if not db.mark_saved(conn, report_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No import waiting for review with that id.")
    conn.commit()
    return ReportOut.model_validate(_saved_report(conn, report_id))


@imports.delete("/{report_id}", status_code=status.HTTP_204_NO_CONTENT, responses=NOT_FOUND)
def discard_import(report_id: int, conn: db.Conn = Depends(get_conn)) -> None:
    """Discard an import without saving it. Its results are deleted."""
    _pending_report(conn, report_id)
    db.delete_report(conn, report_id)
    conn.commit()


class ExportOut(BaseModel):
    """What an uploaded health record export held, by collection day."""

    days: int = Field(description="Days with lab results in the export.")
    new: list[ReportOut] = Field(
        description="One import per new visit day, waiting for review, oldest first."
    )
    waiting: list[int] = Field(
        description="Ids of imports from an earlier upload that hold some of these results "
        "and are still waiting for review."
    )
    already_saved: int = Field(description="Days whose results are all saved already.")


exports = APIRouter(
    prefix="/record-exports", tags=["imports"], dependencies=[Depends(no_demo)]
)


@exports.post(
    "",
    status_code=status.HTTP_201_CREATED,
    responses={
        400: {"model": Error, "description": "Not an export, unreadable, or no lab results."},
        413: {"model": Error, "description": "Over 60 MB, or unzips to too much."},
    },
)
async def create_export_import(file: UploadFile, conn: db.Conn = Depends(get_conn)) -> ExportOut:
    """Upload a health record export: a portal's zip as it came, or one C-CDA XML file.

    Each visit day with new lab results becomes an import waiting for review.
    Results already stored are skipped by the lab's order id, so the same
    export can be uploaded again safely.
    """
    data = await file.read(MAX_EXPORT_BYTES + 1)
    try:
        outcome = store_export(conn, data)
    except UploadRejected as e:
        conn.rollback()
        raise HTTPException(e.status_code, e.message) from None
    conn.commit()
    return ExportOut(
        days=outcome.days,
        new=[ReportOut.model_validate(_pending_report(conn, i)) for i in outcome.new],
        waiting=outcome.waiting,
        already_saved=outcome.saved,
    )


class ResultsFileOut(BaseModel):
    """What an uploaded results file held, by collection date."""

    days: int = Field(description="Dates with results in the file.")
    new: list[ReportOut] = Field(
        description="One import per new draw, waiting for review, oldest first."
    )
    waiting: list[int] = Field(
        description="Ids of imports from an earlier upload of the same draws, still "
        "waiting for review."
    )
    already_saved: int = Field(description="Draws saved already, with these same results.")


files = APIRouter(prefix="/results-files", tags=["imports"], dependencies=[Depends(no_demo)])


@files.post(
    "",
    status_code=status.HTTP_201_CREATED,
    responses={400: {"model": Error, "description": "Not a results file, or a line is wrong."}},
)
async def create_results_file_import(
    file: UploadFile, conn: db.Conn = Depends(get_conn)
) -> ResultsFileOut:
    """Upload a results file: results written out by hand, for a draw with no report to read.

    A CSV whose first line names its columns: date, test and value, and
    optionally unit, range and panel. Each date becomes an import waiting
    for review, its results marked "manual". Nothing is filled in that the
    file doesn't say: a line with no range is never flagged. A draw already
    stored with the same results is skipped.
    """
    data = await file.read(results_file.MAX_BYTES + 1)
    try:
        outcome = store_results_file(conn, data)
    except UploadRejected as e:
        conn.rollback()
        raise HTTPException(e.status_code, e.message) from None
    conn.commit()
    return ResultsFileOut(
        days=outcome.days,
        new=[ReportOut.model_validate(_pending_report(conn, i)) for i in outcome.new],
        waiting=outcome.waiting,
        already_saved=outcome.saved,
    )


router.include_router(imports)
router.include_router(exports)
router.include_router(files)
