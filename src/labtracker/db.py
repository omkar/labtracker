"""Postgres storage for reports and their results.

Functions take an open psycopg connection and do not commit; the caller
owns the transaction. Connect with DATABASE_URL, e.g. a local Postgres in
development or a Neon connection string.
"""

import hashlib
import os
from dataclasses import dataclass, fields
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from labtracker.parser import NotReported, Report, Result, SkippedTable, read_value
from labtracker.ranges import parse_range

SCHEMA = Path(__file__).with_name("schema.sql")

# Every connection returns rows as dicts.
Conn = psycopg.Connection[dict[str, Any]]


NOTE_MAX = 200  # characters in a draw's note: a line, not a journal


class DuplicateReport(Exception):
    """The same PDF is already stored, saved or waiting for review."""

    def __init__(self, report_id: int, status: str):
        super().__init__(f"already stored as report {report_id} ({status})")
        self.report_id = report_id
        self.status = status


@dataclass
class StoredReport:
    id: int
    collected_on: date | None
    page_count: int | None
    status: str
    imported_at: datetime
    result_count: int
    flagged_count: int
    scanned: bool = False  # read from a scan with OCR
    by_hand: bool = False  # written out in a results file, not read from a lab's report
    left_out: int = 0  # rows read from the scan that weren't ticked as matching it
    note: str | None = None  # what the person wrote about the day it was collected


@dataclass
class StripRef:
    """A stored strip: the picture of a printed line on a scan, by id, and its size in pixels."""

    id: int
    width: int
    height: int


@dataclass
class StoredResult:
    id: int
    report_id: int
    position: int
    page: int | None
    panel: str | None
    test: str
    loinc: str | None
    value: str
    value_num: Decimal | None
    unit: str | None
    ref_range: str | None
    lab_flag: str | None
    computed_flag: str | None
    source: str
    confirmed: bool
    value_cmp: str | None = None
    ref_zones: list | None = None
    zone: str | None = None
    ocr_check: str | None = None
    # A scanned row's strip: the picture of its printed line, by id, and its
    # size in pixels. Filled by report_results.
    strip_id: int | None = None
    strip_width: int | None = None
    strip_height: int | None = None

    @property
    def flagged(self) -> bool:
        return bool(self.lab_flag or self.computed_flag)


def connect(url: str | None = None) -> Conn:
    url = url or os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("Set DATABASE_URL to a Postgres connection string.")
    return psycopg.connect(url, row_factory=dict_row)


def init_db(conn: Conn) -> None:
    conn.execute(SCHEMA.read_text())


def file_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def computed_flag(
    value: str, value_num: float | None, ref_range: str | None, value_cmp: str | None = None
) -> str | None:
    """Our own check of a value against the range printed beside it.

    A censored value ("<10") is flagged only when all of it is outside.
    """
    if not ref_range:
        return None
    ref = parse_range(ref_range)
    if ref.numeric:
        if value_num is None:
            return None
        return ref.flag(value_num, value_cmp)
    # Text ranges such as "NEGATIVE": flag only a different word.
    if value.strip().upper() != ref.raw.strip().upper():
        return "A"
    return None


def save_report(
    conn: Conn,
    report: Report,
    sha256: str,
    status: str = "saved",
) -> int:
    """Store a parsed report. Imports start as "pending" until reviewed."""
    existing = conn.execute(
        "SELECT id, status FROM reports WHERE file_sha256 = %s", (sha256,)
    ).fetchone()
    if existing:
        raise DuplicateReport(existing["id"], existing["status"])

    row = conn.execute(
        "INSERT INTO reports (collected_on, file_sha256, page_count, status, layout, order_ids)"
        " VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
        (
            report.collected, sha256, report.pages or None, status, report.layout,
            report.source_ids or None,
        ),
    ).fetchone()
    assert row is not None  # INSERT ... RETURNING always gives a row
    report_id = row["id"]
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO results (report_id, position, page, panel, test, loinc, value,"
            " value_num, unit, ref_range, lab_flag, computed_flag, value_cmp, ref_zones, zone,"
            " source, confirmed, ocr_check)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            [_result_row(report_id, i, r) for i, r in enumerate(report.results)],
        )
        strips = [(i, r) for i, r in enumerate(report.results) if r.strip and r.box]
        if strips:
            cur.executemany(
                "INSERT INTO scan_strips"
                " (report_id, result_id, page, x0, top, x1, bottom, width, height, png)"
                " SELECT report_id, id, %s, %s, %s, %s, %s, %s, %s, %s FROM results"
                " WHERE report_id = %s AND position = %s",
                [
                    (r.page or 1, *r.box, r.strip.width, r.strip.height, r.strip.png, report_id, i)
                    for i, r in strips
                    if r.strip and r.box
                ],
            )
        if report.collected_at and report.collected_strip:
            page, box = report.collected_at
            strip = report.collected_strip
            cur.execute(
                "INSERT INTO scan_strips (report_id, page, x0, top, x1, bottom, width, height, png)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (report_id, page, *box, strip.width, strip.height, strip.png),
            )
        if report.skipped:
            cur.executemany(
                "INSERT INTO skipped_tables (report_id, page, heading, header)"
                " VALUES (%s, %s, %s, %s)",
                [(report_id, t.page, t.heading, t.header) for t in report.skipped],
            )
        if report.not_reported:
            cur.executemany(
                "INSERT INTO not_reported (report_id, page, panel, test, text)"
                " VALUES (%s, %s, %s, %s, %s)",
                [(report_id, n.page, n.panel, n.test, n.text) for n in report.not_reported],
            )
    return report_id


def skipped_tables(conn: Conn, report_id: int) -> list[SkippedTable]:
    rows = conn.execute(
        "SELECT page, heading, header FROM skipped_tables WHERE report_id = %s ORDER BY id",
        (report_id,),
    ).fetchall()
    return [SkippedTable(**row) for row in rows]


def not_reported(conn: Conn, report_id: int) -> list[NotReported]:
    rows = conn.execute(
        "SELECT page, panel, test, text FROM not_reported WHERE report_id = %s ORDER BY id",
        (report_id,),
    ).fetchall()
    return [NotReported(**row) for row in rows]


def _result_row(report_id: int, position: int, r: Result) -> tuple:
    return (
        report_id,
        position,
        r.page,
        r.panel,
        r.test,
        r.loinc,
        r.value,
        r.value_num,
        r.unit,
        r.ref_range,
        r.lab_flag,
        computed_flag(r.value, r.value_num, r.ref_range, r.value_cmp),
        r.value_cmp,
        Jsonb(r.zones) if r.zones is not None else None,
        r.zone,
        r.source,
        r.source != "ocr",  # an OCR'd value counts only once a person confirms it
        r.check,
    )


_REPORTS_SQL = """
    SELECT r.id, r.collected_on, r.page_count, r.status, r.imported_at,
           count(x.id) FILTER (WHERE x.confirmed OR r.status = 'pending') AS result_count,
           count(x.id) FILTER (
               WHERE x.confirmed AND (x.lab_flag IS NOT NULL OR x.computed_flag IS NOT NULL)
           ) AS flagged_count,
           coalesce(bool_or(x.source = 'ocr'), false) AS scanned,
           coalesce(r.layout = 'results-file', false) AS by_hand,
           count(x.id) FILTER (WHERE x.source = 'ocr' AND NOT x.confirmed) AS left_out,
           n.note
    FROM reports r LEFT JOIN results x ON x.report_id = r.id
         LEFT JOIN draw_notes n ON n.collected_on = r.collected_on
    {where}
    GROUP BY r.id, n.note
    ORDER BY r.collected_on DESC NULLS LAST, r.id DESC
"""


def list_reports(conn: Conn) -> list[StoredReport]:
    """Saved reports, newest first. Imports still under review are left out."""
    rows = conn.execute(_REPORTS_SQL.format(where="WHERE r.status = 'saved'")).fetchall()
    return [StoredReport(**row) for row in rows]


def get_report(conn: Conn, report_id: int) -> StoredReport | None:
    row = conn.execute(
        _REPORTS_SQL.format(where="WHERE r.id = %s"), (report_id,)
    ).fetchone()
    return StoredReport(**row) if row else None


def report_results(conn: Conn, report_id: int) -> list[StoredResult]:
    rows = conn.execute(
        "SELECT x.*, s.id AS strip_id, s.width AS strip_width, s.height AS strip_height"
        " FROM results x LEFT JOIN scan_strips s ON s.result_id = x.id"
        " WHERE x.report_id = %s ORDER BY x.position",
        (report_id,),
    ).fetchall()
    return [_stored(row) for row in rows]



def _stored(row: dict) -> StoredResult:
    """A stored result from its row. Columns an older database still has are ignored."""
    names = {f.name for f in fields(StoredResult)}
    return StoredResult(**{k: v for k, v in row.items() if k in names})

def notes(conn: Conn) -> dict[date, str]:
    """The note written about each collection date that has one."""
    rows = conn.execute("SELECT collected_on, note FROM draw_notes").fetchall()
    return {row["collected_on"]: row["note"] for row in rows}


def clean_note(text: str) -> str:
    """A note as it is kept: one line, with single spaces."""
    return " ".join(text.split())


def set_note(conn: Conn, collected_on: date, text: str) -> None:
    """Write the note for a collection date, replacing any there. An empty note removes it."""
    note = clean_note(text)
    if len(note) > NOTE_MAX:
        raise ValueError(f"A note can be up to {NOTE_MAX} characters.")
    if not note:
        conn.execute("DELETE FROM draw_notes WHERE collected_on = %s", (collected_on,))
        return
    conn.execute(
        "INSERT INTO draw_notes (collected_on, note) VALUES (%s, %s)"
        " ON CONFLICT (collected_on) DO UPDATE SET note = EXCLUDED.note",
        (collected_on, note),
    )


def date_strip(conn: Conn, report_id: int) -> StripRef | None:
    """The strip of a scanned report's collection date, as printed."""
    row = conn.execute(
        "SELECT id, width, height FROM scan_strips WHERE report_id = %s AND result_id IS NULL",
        (report_id,),
    ).fetchone()
    return StripRef(**row) if row else None


def set_collected(conn: Conn, report_id: int, collected: date) -> bool:
    """Set the collection date of a pending import, as checked by a person."""
    cur = conn.execute(
        "UPDATE reports SET collected_on = %s WHERE id = %s AND status = 'pending'",
        (collected, report_id),
    )
    return cur.rowcount == 1


def strip_png(conn: Conn, strip_id: int) -> bytes | None:
    """The picture of a scanned row's printed line, as PNG."""
    row = conn.execute("SELECT png FROM scan_strips WHERE id = %s", (strip_id,)).fetchone()
    return bytes(row["png"]) if row else None


def confirm_ocr(
    conn: Conn, report_id: int, values: dict[int, str], ranges: dict[int, str] | None = None
) -> int:
    """Confirm OCR'd results of a pending import, each with its value as checked.

    values maps a result id to the value the person confirmed, which may
    correct what OCR read. ranges does the same for the range, as a misread
    range changes the flag; a blank range means the row has none. A range
    is taken only for a row confirmed in values. Rows not in values stay
    unconfirmed and are left out of the results. Returns how many were confirmed.
    """
    ranges = ranges or {}
    count = 0
    for result_id, value in values.items():
        value = value.strip()
        if not value:
            continue
        row = conn.execute(
            "SELECT x.value, x.ref_range, x.unit"
            " FROM results x JOIN reports r ON r.id = x.report_id"
            " WHERE x.id = %s AND x.report_id = %s AND x.source = 'ocr'"
            " AND r.status = 'pending'",
            (result_id, report_id),
        ).fetchone()
        if row is None:
            continue
        ref_range, unit = row["ref_range"], row["unit"]
        if result_id in ranges:
            ref_range = ranges[result_id].strip() or None
            if ref_range and unit is None:
                unit = parse_range(ref_range).unit
        num, cmp = read_value(value)
        conn.execute(
            "UPDATE results SET value = %s, value_num = %s, value_cmp = %s, ref_range = %s,"
            " unit = %s, computed_flag = %s, confirmed = true WHERE id = %s",
            (value, num, cmp, ref_range, unit, computed_flag(value, num, ref_range, cmp), result_id),
        )
        count += 1
    return count


def saved_results(conn: Conn, key: str | None = None) -> list[tuple[date | None, StoredResult]]:
    """Confirmed results of saved reports, oldest report first, with its collection date.

    A test's key is its LOINC code, or its printed name when there is none,
    the same key the flowsheet groups by. Pass one to get only that test.
    """
    rows = conn.execute(
        """
        SELECT r.collected_on, x.* FROM results x JOIN reports r ON r.id = x.report_id
        WHERE r.status = 'saved' AND x.confirmed
          AND (%(key)s::text IS NULL OR coalesce(x.loinc, x.test) = %(key)s::text)
        ORDER BY r.collected_on NULLS FIRST, r.id, x.position
        """,
        {"key": key},
    ).fetchall()
    out = []
    for row in rows:
        collected_on = row.pop("collected_on")
        out.append((collected_on, _stored(row)))
    return out


def mark_saved(conn: Conn, report_id: int) -> bool:
    cur = conn.execute(
        "UPDATE reports SET status = 'saved' WHERE id = %s AND status = 'pending'",
        (report_id,),
    )
    return cur.rowcount == 1


def drop_stale_imports(conn: Conn, older_than_hours: int = 24) -> int:
    """Remove imports that were uploaded but never saved or discarded."""
    cur = conn.execute(
        "DELETE FROM reports WHERE status = 'pending'"
        " AND imported_at < now() - make_interval(hours => %s)",
        (older_than_hours,),
    )
    return cur.rowcount


def previous_units(
    conn: Conn, before: date | None, exclude_report: int | None = None
) -> dict[str, str]:
    """The unit each test had on the latest saved report before a date.

    Keyed by LOINC code when there is one, else by test name.
    """
    rows = conn.execute(
        """
        SELECT DISTINCT ON (key) key, unit FROM (
            SELECT coalesce(x.loinc, x.test) AS key, x.unit, r.collected_on, r.id
            FROM results x JOIN reports r ON r.id = x.report_id
            WHERE r.status = 'saved' AND x.unit IS NOT NULL
              AND (%(before)s::date IS NULL OR r.collected_on < %(before)s::date)
              AND (%(exclude)s::bigint IS NULL OR r.id <> %(exclude)s::bigint)
        ) t
        ORDER BY key, collected_on DESC NULLS LAST, id DESC
        """,
        {"before": before, "exclude": exclude_report},
    ).fetchall()
    return {row["key"]: row["unit"] for row in rows}


def known_units(conn: Conn) -> dict[str, str]:
    """The unit each test has on its latest saved report that gives one.

    Keyed like previous_units. For a result written with no unit, whatever
    its date: what the test's other readings are in.
    """
    return previous_units(conn, None)


def known_panels(conn: Conn) -> dict[str, str]:
    """The panel each test is filed under on its latest saved report, keyed like previous_units."""
    rows = conn.execute(
        """
        SELECT DISTINCT ON (key) key, panel FROM (
            SELECT coalesce(x.loinc, x.test) AS key, x.panel, r.collected_on, r.id
            FROM results x JOIN reports r ON r.id = x.report_id
            WHERE r.status = 'saved' AND x.confirmed AND x.panel IS NOT NULL
        ) t
        ORDER BY key, collected_on DESC NULLS LAST, id DESC
        """
    ).fetchall()
    return {row["key"]: row["panel"] for row in rows}


def stored_key(conn: Conn, sha256: str) -> tuple[int, str] | None:
    """The report stored under a file hash or key, if any: its id and status."""
    row = conn.execute("SELECT id, status FROM reports WHERE file_sha256 = %s", (sha256,)).fetchone()
    return (row["id"], row["status"]) if row else None


def stored_orders(conn: Conn, order_ids: list[str]) -> dict[str, tuple[int, str]]:
    """Which of these lab order ids are already stored: id -> (report id, status)."""
    rows = conn.execute(
        "SELECT o.order_id, r.id, r.status FROM reports r, unnest(r.order_ids) AS o(order_id)"
        " WHERE r.order_ids && %s::text[] AND o.order_id = ANY(%s::text[])",
        (order_ids, order_ids),
    ).fetchall()
    return {row["order_id"]: (row["id"], row["status"]) for row in rows}


def pending_reports(conn: Conn) -> list[StoredReport]:
    """Imports waiting for review, oldest collection date first."""
    rows = conn.execute(_REPORTS_SQL.format(where="WHERE r.status = 'pending'")).fetchall()
    reports = [StoredReport(**row) for row in rows]
    return sorted(reports, key=lambda r: (r.collected_on is None, r.collected_on or date.min, r.id))


def delete_report(conn: Conn, report_id: int) -> bool:
    cur = conn.execute("DELETE FROM reports WHERE id = %s", (report_id,))
    return cur.rowcount == 1


if __name__ == "__main__":
    # python -m labtracker.db  -> create tables in DATABASE_URL
    with connect() as conn:
        init_db(conn)
    print("Tables ready.")
