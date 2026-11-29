"""Uploading a health record export (made-up fixtures from make_ccd_fixture.py)."""

import io
import zipfile
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from labtracker import db as store
from labtracker.app import app, get_conn
from labtracker.imports import (
    UploadRejected,
    export_documents,
    is_record_export,
    store_export,
)

FIXTURES = Path(__file__).parent / "fixtures"
SUMMARY = (FIXTURES / "ccd_summary.xml").read_bytes()
VISIT = (FIXTURES / "ccd_visit.xml").read_bytes()


def export_zip(*documents: bytes, extra: bool = True) -> bytes:
    """A zip laid out like a portal's export: the DOC files plus a viewer and a readme."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for i, doc in enumerate(documents, 1):
            zf.writestr(f"IHE_XDM/Test1/DOC{i:04d}.XML", doc)
        if extra:
            zf.writestr("IHE_XDM/Test1/METADATA.XML", "<Metadata/>")
            zf.writestr("IHE_XDM/Test1/STYLE.XSL", "<xsl/>")
            zf.writestr("INDEX.HTM", "<html></html>")
            zf.writestr("README - Open for Instructions.TXT", "Unzip this file.")
    return buf.getvalue()


EXPORT = export_zip(SUMMARY, VISIT)


@pytest.fixture
def client(db):
    app.dependency_overrides[get_conn] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


# Reading the upload


def test_record_exports_are_told_apart_from_pdfs():
    assert is_record_export(EXPORT)
    assert is_record_export(SUMMARY)
    assert is_record_export(b"\xef\xbb\xbf  <ClinicalDocument/>")
    assert not is_record_export(b"%PDF-1.7")


def test_only_the_clinical_documents_are_read_from_the_zip():
    assert export_documents(EXPORT) == [SUMMARY, VISIT]


def test_one_xml_file_is_its_own_document():
    assert export_documents(SUMMARY) == [SUMMARY]


def test_zip_without_documents_is_refused():
    with pytest.raises(UploadRejected, match="No health records were found"):
        export_documents(export_zip())


def test_password_protected_zip_is_refused():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("IHE_XDM/Test1/DOC0001.XML", SUMMARY)
    data = bytearray(buf.getvalue())
    # Set the "encrypted" bit in the local and central headers.
    for sig, offset in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        at = data.find(sig)
        data[at + offset] |= 0x1
    with pytest.raises(UploadRejected, match="password protected"):
        export_documents(bytes(data))


def test_damaged_zip_is_refused():
    with pytest.raises(UploadRejected, match="could not be opened"):
        export_documents(b"PK\x03\x04 not really a zip")


def test_limits(monkeypatch):
    monkeypatch.setattr("labtracker.imports.MAX_UNZIPPED_BYTES", 100)
    with pytest.raises(UploadRejected) as e:
        export_documents(EXPORT)
    assert e.value.status_code == 413
    monkeypatch.setattr("labtracker.imports.MAX_EXPORT_BYTES", 10)
    with pytest.raises(UploadRejected) as e:
        export_documents(EXPORT)
    assert e.value.status_code == 413


# Storing it


def test_each_visit_day_is_stored_for_review(db):
    outcome = store_export(db, EXPORT)
    assert outcome.days == 3
    assert outcome.waiting == [] and outcome.saved == 0
    dates = [store.get_report(db, i).collected_on for i in outcome.new]  # type: ignore[union-attr]
    assert dates == [date(2024, 1, 10), date(2024, 3, 4), date(2024, 6, 20)]
    assert {store.get_report(db, i).status for i in outcome.new} == {"pending"}  # type: ignore[union-attr]
    assert [r.test for r in store.report_results(db, outcome.new[0])][:2] == ["CHOLESTEROL", "HDL"]


def test_uploading_again_adds_nothing(db):
    first = store_export(db, EXPORT)
    again = store_export(db, EXPORT)
    assert again.new == [] and again.waiting == first.new and again.saved == 0

    for rid in first.new:
        store.mark_saved(db, rid)
    later = store_export(db, EXPORT)
    assert (later.new, later.waiting, later.saved) == ([], [], 3)


def test_only_new_orders_come_in(db):
    # The visit file holds the lipid order of Jan 10. Save it first.
    (visit,) = store_export(db, VISIT).new
    store.mark_saved(db, visit)

    outcome = store_export(db, EXPORT)
    assert len(outcome.new) == 3  # Jan 10 still has its glucose order to come
    jan = store.report_results(db, outcome.new[0])
    assert [r.test for r in jan] == ["GLUCOSE, RANDOM"]


def test_stale_imports_do_not_block_a_new_upload(db):
    first = store_export(db, EXPORT)
    db.execute("UPDATE reports SET imported_at = now() - interval '2 days'")
    again = store_export(db, EXPORT)
    assert len(again.new) == 3 and set(again.new).isdisjoint(first.new)


@pytest.mark.parametrize(
    "data, message",
    [
        (b"<html><body>hi</body></html>", "That file is not a PDF or a health record export"),
        (b"<oops", "That file is not a PDF or a health record export"),
        (
            b'<ClinicalDocument xmlns="urn:hl7-org:v3"><component/></ClinicalDocument>',
            "No lab results were found",
        ),
    ],
)
def test_unreadable_exports_are_refused(db, data, message):
    with pytest.raises(UploadRejected, match=message):
        store_export(db, data)


# The import page


def page_upload(client, data: bytes, name="HealthSummary.zip"):
    return client.post(
        "/import", files={"file": (name, data, "application/zip")}, follow_redirects=False
    )


def test_page_lists_the_visits_to_check(client):
    resp = page_upload(client, EXPORT)
    assert resp.status_code == 200
    assert "Lab results on 3 days: 3 new." in resp.text
    assert resp.text.count('<a href="/import/') == 3
    assert "Start checking" in resp.text


def test_page_says_when_nothing_is_new(client, db):
    for rid in store_export(db, EXPORT).new:
        store.mark_saved(db, rid)
    resp = page_upload(client, EXPORT)
    assert "Nothing new" in resp.text
    assert "3 already saved" in resp.text


def test_page_shows_a_refused_export(client):
    resp = page_upload(client, export_zip())
    assert resp.status_code == 400
    assert "No health records were found" in resp.text


def test_saving_a_visit_goes_on_to_the_next(client, db):
    ids = store_export(db, EXPORT).new
    review = client.get(f"/import/{ids[0]}")
    assert "2 more imports to check after this one" in review.text

    resp = client.post(f"/import/{ids[0]}/save", follow_redirects=False)
    assert resp.headers["location"] == f"/import/{ids[1]}"
    resp = client.post(f"/import/{ids[1]}/discard", follow_redirects=False)
    assert resp.headers["location"] == f"/import/{ids[2]}"
    resp = client.post(f"/import/{ids[2]}/save", follow_redirects=False)
    assert resp.headers["location"] == f"/reports/{ids[2]}"


# The API


def api_upload(client, data: bytes, path="/api/v1/record-exports"):
    return client.post(path, files={"file": ("HealthSummary.zip", data, "application/zip")})


def test_api_upload(client):
    resp = api_upload(client, EXPORT)
    assert resp.status_code == 201
    body = resp.json()
    assert body["days"] == 3 and body["waiting"] == [] and body["already_saved"] == 0
    assert [r["collected_on"] for r in body["new"]] == ["2024-01-10", "2024-03-04", "2024-06-20"]
    assert {r["status"] for r in body["new"]} == {"pending"}

    again = api_upload(client, EXPORT).json()
    assert again["new"] == [] and again["waiting"] == [r["id"] for r in body["new"]]


def test_api_refuses_a_bad_export(client):
    resp = api_upload(client, b"PK\x03\x04 broken")
    assert resp.status_code == 400
    assert resp.json()["detail"].startswith("The zip could not be opened")


def test_pdf_endpoint_points_an_export_elsewhere(client):
    resp = api_upload(client, EXPORT, path="/api/v1/imports")
    assert resp.status_code == 400
    assert "/api/v1/record-exports" in resp.json()["detail"]
