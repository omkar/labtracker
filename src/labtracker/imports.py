"""Checking an upload and storing it for review.

An upload is a lab report PDF, or a record export: the zip a patient
portal such as Kaiser Permanente's MyChart gives for "Download health
summary", or one C-CDA XML file from it. Or it is a results file: a CSV of
results written out by hand, for a draw with no report to read.

Used by both the import page and the JSON API, so they accept and refuse
the same files with the same messages.
"""

import hashlib
import io
import re
import zipfile
from dataclasses import dataclass, field

from labtracker import ccd, db, ocr, results_file
from labtracker.parser import Report, parse_report

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
# A record export holds years of visits, so it may be larger than a PDF.
MAX_EXPORT_BYTES = 60 * 1024 * 1024
# Limits on what a zip unpacks to, so a crafted zip can't fill memory.
MAX_EXPORT_FILES = 2000
MAX_UNZIPPED_BYTES = 400 * 1024 * 1024

# The clinical documents in an IHE XDM zip; the rest is a viewer and a PDF.
_XDM_DOCUMENT = re.compile(r"^IHE_XDM/[^/]+/DOC\d+\.XML$", re.I)


class UploadRejected(Exception):
    """The file can't be imported. The message is safe to show the user."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def read_upload(data: bytes) -> Report:
    """Parse an uploaded file, or raise UploadRejected saying why not.

    Pass at most MAX_UPLOAD_BYTES + 1 bytes, so an oversized file is caught
    without reading all of it.
    """
    if len(data) > MAX_UPLOAD_BYTES:
        raise UploadRejected(
            "That file is over 20 MB. Lab reports are usually well under 1 MB.", 413
        )
    if not data.startswith(b"%PDF"):
        if is_record_export(data):
            raise UploadRejected(
                "That looks like a health record export, not a PDF. "
                "Upload it to /api/v1/record-exports."
            )
        if results_file.detects(data):
            raise UploadRejected(
                "That looks like a results file, not a PDF. Upload it to /api/v1/results-files."
            )
        raise UploadRejected("That file is not a PDF.")
    try:
        report = parse_report(io.BytesIO(data))
    except ocr.OcrUnavailable as e:
        raise UploadRejected(
            "This PDF is a scan, with no text to read. Reading scans needs Tesseract OCR, "
            "which isn't installed on this server.",
            503,
        ) from e
    except Exception as e:
        # Don't log the file or the error text: either can hold results.
        raise UploadRejected(
            "The PDF could not be opened. It may be damaged or password protected."
        ) from e
    if not report.results:
        raise UploadRejected(
            "No results were found. The parser reads Quest patient reports, Quest results "
            "printed from a records portal, Boston Heart reports, and scans of older Quest "
            "and LabCorp reports; this one may use a different layout."
        )
    return report


def store_pending(conn: db.Conn, report: Report, data: bytes) -> int:
    """Store a parsed report for review. Raises db.DuplicateReport if it's already in.

    Clears imports left pending for over a day first. Does not commit.
    """
    db.drop_stale_imports(conn)
    return db.save_report(conn, report, db.file_hash(data), status="pending")


def is_record_export(data: bytes) -> bool:
    """A zip, or an XML file: what a record export is, as opposed to a PDF."""
    head = data[:512].lstrip(b"\xef\xbb\xbf \t\r\n")
    return data.startswith(b"PK\x03\x04") or head.startswith(b"<")


def export_documents(data: bytes) -> list[bytes]:
    """The C-CDA documents in an uploaded export, or raise UploadRejected saying why not."""
    if len(data) > MAX_EXPORT_BYTES:
        raise UploadRejected("That file is over 60 MB, too big for a record export.", 413)
    if not data.startswith(b"PK"):
        return [data]
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            members = [i for i in zf.infolist() if _XDM_DOCUMENT.match(i.filename)]
            if not members:
                raise UploadRejected(
                    "No health records were found in this zip. Upload the zip from your "
                    "patient portal's \"Download health summary\" as it came, or one of the "
                    "DOC files in its IHE_XDM folder."
                )
            if len(members) > MAX_EXPORT_FILES or (
                sum(i.file_size for i in members) > MAX_UNZIPPED_BYTES
            ):
                raise UploadRejected("This zip unpacks to more than a record export holds.", 413)
            if any(i.flag_bits & 0x1 for i in members):
                raise UploadRejected(
                    "This export is password protected. Download it again without a "
                    "password, or unzip it and upload the DOC files one at a time."
                )
            documents = []
            for info in sorted(members, key=lambda i: i.filename):
                with zf.open(info) as f:
                    # file_size comes from the zip itself; read no more than it says.
                    documents.append(f.read(info.file_size + 1)[: info.file_size])
            return documents
    except (zipfile.BadZipFile, zipfile.LargeZipFile, EOFError, ValueError) as e:
        raise UploadRejected("The zip could not be opened. It may be damaged.") from e


@dataclass
class ExportImport:
    """What an uploaded record export or results file held, by collection day."""

    days: int = 0  # days with lab results in the file
    new: list[int] = field(default_factory=list)  # reports stored for review, oldest first
    waiting: list[int] = field(default_factory=list)  # earlier imports still to review
    saved: int = 0  # days already saved, in full


def store_export(conn: db.Conn, data: bytes) -> ExportImport:
    """Store each new visit day of a record export for review.

    Orders already stored, saved or waiting for review, are skipped by the
    lab's order id, so the same export (or next year's) can be uploaded
    again and only new results come in. Does not commit.
    """
    documents = export_documents(data)
    try:
        found = ccd.orders(documents)
    except ccd.NotCcd as e:
        raise UploadRejected(
            "That file is not a PDF or a health record export (C-CDA XML)."
        ) from e
    except Exception as e:
        # Don't log the file or the error text: either can hold results.
        raise UploadRejected("The health record could not be read. It may be damaged.") from e
    if not found:
        raise UploadRejected("No lab results were found in this health record.")

    db.drop_stale_imports(conn)
    stored = db.stored_orders(conn, list(found))
    outcome = ExportImport(days=len(set(found.values())))
    outcome.waiting = sorted({rid for rid, status in stored.values() if status == "pending"})
    new_days = {day for oid, day in found.items() if oid not in stored}
    saved_days = {day for oid, day in found.items() if stored.get(oid, (0, ""))[1] == "saved"}
    pending_days = {day for oid, day in found.items() if stored.get(oid, (0, ""))[1] == "pending"}
    outcome.saved = len(saved_days - new_days - pending_days)

    for report in ccd.read_ccd(documents, skip=stored.keys()):
        key = hashlib.sha256("\n".join(sorted(report.source_ids)).encode()).hexdigest()
        outcome.new.append(db.save_report(conn, report, f"ccd:{key}", status="pending"))
    return outcome


def store_results_file(conn: db.Conn, data: bytes) -> ExportImport:
    """Store each new draw of a results file for review.

    A draw already stored with the same results, saved or waiting for
    review, is skipped, so a file can be added to and uploaded again. A
    draw whose results differ comes in as a new import beside the first.
    Does not commit.
    """
    try:
        found = results_file.lines(data)
    except results_file.Rejected as e:
        raise UploadRejected(e.message) from e
    db.drop_stale_imports(conn)
    reports = results_file.reports(found, db.known_panels(conn))
    outcome = ExportImport(days=len(reports))
    for report in reports:
        key = results_file.key(report)
        stored = db.stored_key(conn, key)
        if stored is None:
            outcome.new.append(db.save_report(conn, report, key, status="pending"))
        elif stored[1] == "pending":
            outcome.waiting.append(stored[0])
        else:
            outcome.saved += 1
    return outcome
