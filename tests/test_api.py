from datetime import date

import pytest
from fastapi.testclient import TestClient

from labtracker import db as store
from labtracker import sample_data
from labtracker.app import app, get_conn
from labtracker.parser import Report, Result


@pytest.fixture
def client(db):
    app.dependency_overrides[get_conn] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


@pytest.fixture
def saved(db):
    """The six made-up reports, saved. Returns their ids, oldest first."""
    ids = sample_data.load(db)
    db.commit()
    return ids


def upload(client, data: bytes, name="report.pdf"):
    return client.post("/api/v1/imports", files={"file": (name, data, "application/pdf")})


# Reports


def test_no_reports(client):
    resp = client.get("/api/v1/reports")
    assert resp.status_code == 200
    assert resp.json() == []


def test_lists_saved_reports_newest_first(client, saved):
    body = client.get("/api/v1/reports").json()
    assert [r["id"] for r in body] == list(reversed(saved))
    newest = body[0]
    assert newest["collected_on"] == "2026-11-12"
    assert newest["status"] == "saved"
    assert set(newest) == {
        "id", "collected_on", "page_count", "status", "imported_at",
        "result_count", "flagged_count", "scanned", "left_out", "note", "by_hand",
    }
    assert (newest["scanned"], newest["left_out"], newest["note"]) == (False, 0, None)


def test_get_one_report(client, saved):
    body = client.get(f"/api/v1/reports/{saved[0]}").json()
    assert body["id"] == saved[0]
    assert body["collected_on"] == "2024-03-14"
    assert body["result_count"] > 0


def test_missing_report_is_404_with_a_message(client, saved):
    resp = client.get("/api/v1/reports/999999")
    assert resp.status_code == 404
    assert resp.json() == {"detail": "No saved report with that id."}


def test_report_id_must_be_a_number(client):
    assert client.get("/api/v1/reports/latest").status_code == 422


# Imports


def test_upload_creates_a_pending_import(client, sample_report):
    resp = upload(client, sample_report.read_bytes())
    assert resp.status_code == 201
    body = resp.json()
    assert body["status"] == "pending"
    assert body["result_count"] == 26
    assert resp.headers["location"] == f"/api/v1/imports/{body['id']}"

    # Pending imports are not reports yet.
    assert client.get("/api/v1/reports").json() == []
    assert client.get(f"/api/v1/reports/{body['id']}").status_code == 404
    assert client.get(f"/api/v1/imports/{body['id']}").json() == body


def test_save_import(client, sample_report):
    rid = upload(client, sample_report.read_bytes()).json()["id"]
    resp = client.post(f"/api/v1/imports/{rid}/save")
    assert resp.status_code == 200
    assert resp.json()["status"] == "saved"
    assert [r["id"] for r in client.get("/api/v1/reports").json()] == [rid]
    # It's no longer an import, so saving again is a 404.
    assert client.post(f"/api/v1/imports/{rid}/save").status_code == 404
    assert client.get(f"/api/v1/imports/{rid}").status_code == 404


def test_discard_import(client, sample_report):
    rid = upload(client, sample_report.read_bytes()).json()["id"]
    resp = client.delete(f"/api/v1/imports/{rid}")
    assert resp.status_code == 204
    assert resp.content == b""
    assert client.get(f"/api/v1/imports/{rid}").status_code == 404
    assert client.delete(f"/api/v1/imports/{rid}").status_code == 404


def test_discard_does_not_touch_saved_reports(client, saved):
    assert client.delete(f"/api/v1/imports/{saved[0]}").status_code == 404
    assert client.get(f"/api/v1/reports/{saved[0]}").status_code == 200


def test_same_pdf_twice_is_a_conflict(client, sample_report):
    data = sample_report.read_bytes()
    rid = upload(client, data).json()["id"]

    pending = upload(client, data)
    assert pending.status_code == 409
    assert pending.headers["location"] == f"/api/v1/imports/{rid}"

    client.post(f"/api/v1/imports/{rid}/save")
    saved = upload(client, data)
    assert saved.status_code == 409
    assert saved.headers["location"] == f"/api/v1/reports/{rid}"
    assert saved.json() == {"detail": f"This PDF is already stored as report {rid} (saved)."}


@pytest.mark.parametrize(
    "data, status, message",
    [
        (b"hello", 400, "That file is not a PDF."),
        (b"%PDF-1.7 not really", 400, "The PDF could not be opened."),
    ],
)
def test_bad_uploads_are_refused(client, data, status, message):
    resp = upload(client, data)
    assert resp.status_code == status
    assert resp.json()["detail"].startswith(message)


def test_oversized_upload_is_413(client, monkeypatch):
    monkeypatch.setattr("labtracker.imports.MAX_UPLOAD_BYTES", 10)
    monkeypatch.setattr("labtracker.api.MAX_UPLOAD_BYTES", 10)
    resp = upload(client, b"%PDF" + b"x" * 20)
    assert resp.status_code == 413


def test_upload_needs_a_file(client):
    assert client.post("/api/v1/imports").status_code == 422


# Demo mode and the spec


def test_imports_do_not_exist_in_demo(client, saved, sample_report, monkeypatch):
    monkeypatch.setenv("LABTRACKER_DEMO", "1")
    assert upload(client, sample_report.read_bytes()).status_code == 404
    assert client.post(f"/api/v1/imports/{saved[0]}/save").status_code == 404
    # Reading still works.
    assert client.get("/api/v1/reports").status_code == 200


def test_openapi_spec_describes_the_api():
    spec = TestClient(app).get("/openapi.json").json()
    paths = spec["paths"]
    assert {"/api/v1/reports", "/api/v1/reports/{report_id}", "/api/v1/imports"} <= set(paths)
    # HTML pages are not part of the API description.
    assert "/" not in paths
    assert "/tests/{key}" not in paths
    report = spec["components"]["schemas"]["ReportOut"]
    assert report["properties"]["status"]["enum"] == ["pending", "saved"]
    assert "409" in paths["/api/v1/imports"]["post"]["responses"]


# Report results


def test_report_results_in_printed_order(client, saved):
    body = client.get(f"/api/v1/reports/{saved[-1]}/results").json()
    assert body["report"]["id"] == saved[-1]
    results = body["results"]
    assert [r["position"] for r in results] == sorted(r["position"] for r in results)
    chol = next(r for r in results if r["test"] == "CHOLESTEROL, TOTAL")
    assert chol["value"] == "214"
    assert chol["value_num"] == 214.0
    assert chol["loinc"] == "2093-3"
    assert chol["ref_range"] == "<200 mg/dL"
    assert chol["flag"] == "H"
    assert chol["confirmed"] is True
    assert body["not_reported"] == []
    assert body["skipped_tables"] == []


def test_report_results_need_a_saved_report(client, sample_report):
    rid = upload(client, sample_report.read_bytes()).json()["id"]
    assert client.get(f"/api/v1/reports/{rid}/results").status_code == 404


def test_censored_values_and_notes(client, sample_report):
    rid = upload(client, sample_report.read_bytes()).json()["id"]
    client.post(f"/api/v1/imports/{rid}/save")
    body = client.get(f"/api/v1/reports/{rid}/results").json()
    tpo = next(r for r in body["results"] if r["test"] == "THYROID PEROXIDASE ANTIBODIES")
    assert (tpo["value"], tpo["value_num"], tpo["value_cmp"]) == ("<1", 1.0, "<")
    assert tpo["computed_flag"] is None
    assert body["not_reported"] == [
        {"page": body["not_reported"][0]["page"], "panel": body["not_reported"][0]["panel"],
         "test": "BUN/CREATININE RATIO", "text": "SEE NOTE:"},
    ]


def test_zones_for_tiered_labs(client, boston_heart_report):
    rid = upload(client, boston_heart_report.read_bytes()).json()["id"]
    client.post(f"/api/v1/imports/{rid}/save")
    results = client.get(f"/api/v1/reports/{rid}/results").json()["results"]
    tc = next(r for r in results if r["test"] == "Total Cholesterol")
    assert tc["zone"] == "Borderline"
    assert [z["label"] for z in tc["ref_zones"]] == ["Optimal", "Borderline", "Increased"]
    assert {z["level"] for z in tc["ref_zones"]} <= {"in", "borderline", "out", None}


def test_skipped_tables_are_listed(client, report_with_skipped_tables):
    rid = upload(client, report_with_skipped_tables.read_bytes()).json()["id"]
    body = client.get(f"/api/v1/imports/{rid}/results").json()
    assert [t["heading"] for t in body["skipped_tables"]] == [
        "URINALYSIS, MICROSCOPIC",
        "CULTURE, URINE",
    ]


# Import review


def test_import_results_put_rows_to_check_first(client, db, sample_report):
    # An earlier saved report gave glucose in other units.
    earlier = Result(
        panel="P", test="GLUCOSE", value="5.1", value_num=5.1, unit="mmol/L",
        ref_range="3.6-5.5 mmol/L", lab_flag=None, out_of_range=False, loinc="2345-7",
    )
    store.save_report(db, Report(collected=date(2024, 3, 1), results=[earlier]), "earlier")
    db.commit()

    rid = upload(client, sample_report.read_bytes()).json()["id"]
    body = client.get(f"/api/v1/imports/{rid}/results").json()
    assert body["report"]["status"] == "pending"
    rows = body["results"]
    assert rows[0]["test"] == "GLUCOSE"
    assert rows[0]["issues"][0]["label"] == "Unit changed from mmol/L"
    assert rows[0]["issues"][0]["detail"].startswith("The last saved report gave this test in")
    assert all(r["issues"] == [] for r in rows[1:])


def test_import_results_only_for_pending(client, saved):
    assert client.get(f"/api/v1/imports/{saved[0]}/results").status_code == 404


# Tests and history


def test_no_tests_yet(client):
    assert client.get("/api/v1/tests").json() == []


def test_lists_tests_with_latest_reading(client, saved):
    tests = client.get("/api/v1/tests").json()
    assert len(tests) == len(sample_data.TESTS)
    chol = next(t for t in tests if t["key"] == "2093-3")
    assert chol["name"] == "CHOLESTEROL, TOTAL"
    assert chol["reading_count"] == 6
    assert chol["latest"]["value"] == "214"
    assert chol["latest"]["collected_on"] == "2026-11-12"
    assert chol["latest"]["change"] == 21.0  # 193 -> 214
    # A1c was skipped on two reports.
    a1c = next(t for t in tests if t["name"] == "HEMOGLOBIN A1c")
    assert a1c["reading_count"] == 4


def test_test_history_oldest_first(client, saved):
    body = client.get("/api/v1/tests/2093-3").json()
    assert [r["value"] for r in body["readings"]] == ["182", "188", "204", "199", "193", "214"]
    assert [r["change"] for r in body["readings"]] == [None, 6.0, 16.0, -5.0, -6.0, 21.0]
    assert [r["report_id"] for r in body["readings"]] == saved


def test_change_keeps_the_printed_precision(client, saved):
    creat = client.get("/api/v1/tests").json()
    key = next(t["key"] for t in creat if t["name"] == "CREATININE")
    readings = client.get(f"/api/v1/tests/{key}").json()["readings"]
    assert readings[1]["change"] == 0.06  # 1.02 -> 1.08, not 0.06000000000000005


def test_range_change_is_reported(client, saved):
    tests = client.get("/api/v1/tests").json()
    creat = next(t for t in tests if t["name"] == "CREATININE")
    assert creat["range_changed_on"] == "2025-03-11"


def test_test_key_with_a_slash(client, saved):
    tests = client.get("/api/v1/tests").json()
    ratio = next(t for t in tests if t["name"] == "CHOL/HDLC RATIO")
    resp = client.get(f"/api/v1/tests/{ratio['key']}")
    assert resp.status_code == 200
    assert resp.json()["name"] == "CHOL/HDLC RATIO"


def test_unknown_test_is_404(client, saved):
    resp = client.get("/api/v1/tests/0000-0")
    assert resp.status_code == 404
    assert resp.json() == {"detail": "No test with that key."}


# Flags


def test_no_flags_without_reports(client):
    assert client.get("/api/v1/flags").json() == {"report": None, "results": []}


def test_flags_on_the_latest_report(client, saved):
    body = client.get("/api/v1/flags").json()
    assert body["report"]["id"] == saved[-1]
    flagged = {r["test"]: r for r in body["results"]}
    assert "CHOLESTEROL, TOTAL" in flagged
    assert "HDL CHOLESTEROL" not in flagged
    # Outside the printed range but not flagged by the lab: still listed.
    tg = flagged["TRIGLYCERIDES"]
    assert (tg["lab_flag"], tg["computed_flag"]) == (None, "H")
    assert len(body["results"]) == body["report"]["flagged_count"]


# Saving a scanned report: OCR rows count only once confirmed.


def _scanned_import(db) -> int:
    def ocr_row(test, value, ref_range):
        r = Result(
            panel="PANEL", test=test, value=value, value_num=None, unit=None,
            ref_range=ref_range, lab_flag=None, out_of_range=False, loinc=None, page=1,
        )
        r.source = "ocr"
        return r

    report = Report(
        collected=date(2011, 3, 14), pages=1,
        results=[ocr_row("GLUCOSE", "92", "65-99 mg/dL"), ocr_row("AST", "a", "10-40 U/L")],
    )
    rid = store.save_report(db, report, "scan" * 16, status="pending")
    db.commit()
    return rid


def test_save_scan_confirms_the_values_sent(client, db):
    rid = _scanned_import(db)
    rows = {r["test"]: r for r in client.get(f"/api/v1/imports/{rid}/results").json()["results"]}
    assert rows["AST"]["source"] == "ocr" and rows["AST"]["confirmed"] is False

    resp = client.post(
        f"/api/v1/imports/{rid}/save", json={"confirm": {str(rows["AST"]["id"]): "47"}}
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "saved"
    results = client.get(f"/api/v1/reports/{rid}/results").json()["results"]
    confirmed = [r for r in results if r["confirmed"]]
    assert [(r["test"], r["value"], r["computed_flag"]) for r in confirmed] == [
        ("AST", "47", "H"),  # corrected from "a" and flagged against 10-40
    ]
    # The row not sent stays unconfirmed and out of history.
    assert [t["name"] for t in client.get("/api/v1/tests").json()] == ["AST"]


def test_save_scan_with_nothing_confirmed_is_refused(client, db):
    rid = _scanned_import(db)
    for body in (None, {"confirm": {}}, {"confirm": {"1": "  "}}):
        resp = client.post(f"/api/v1/imports/{rid}/save", json=body)
        assert resp.status_code == 422
        assert resp.json()["detail"].startswith("Nothing would be saved.")
    assert client.get(f"/api/v1/imports/{rid}").json()["status"] == "pending"


def test_save_confirm_must_map_ids_to_text(client, db):
    rid = _scanned_import(db)
    resp = client.post(f"/api/v1/imports/{rid}/save", json={"confirm": {"not-an-id": "47"}})
    assert resp.status_code == 422
    assert client.get(f"/api/v1/imports/{rid}").status_code == 200

