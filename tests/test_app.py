import io
from datetime import date

import pytest
from fastapi.testclient import TestClient

from labtracker import db as store
from labtracker.app import app, get_conn
from labtracker.parser import Report, Result


@pytest.fixture
def client(db):
    app.dependency_overrides[get_conn] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def upload(client, data: bytes, name="report.pdf"):
    return client.post(
        "/import", files={"file": (name, data, "application/pdf")}, follow_redirects=False
    )


def test_health():
    resp = TestClient(app).get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_stylesheet_is_served():
    resp = TestClient(app).get("/static/app.css")
    assert resp.status_code == 200
    assert "--flag:" in resp.text


# First run


def test_results_page_shows_first_run_state(client):
    resp = client.get("/")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/html")
    body = resp.text
    assert "No reports yet" in body
    assert "Nothing is sent to an AI service" in body
    assert 'href="/static/app.css"' in body
    assert 'action="/import"' in body


def test_app_bar_marks_the_current_screen(client):
    home = client.get("/").text
    assert '<a href="/" aria-current="page">Results</a>' in home
    assert '<a href="/reports">Reports</a>' in home

    reports = client.get("/reports").text
    assert '<a href="/reports" aria-current="page">Reports</a>' in reports


def test_import_button_shown_outside_demo(client):
    body = client.get("/").text
    assert 'href="/import"' in body
    assert "demo-strip" not in body


def test_pages_load_nothing_from_other_hosts(client, sample_report):
    # Lab results are private. The pages should not pull fonts or scripts
    # from third parties that would see each visit.
    review = client.get(upload(client, sample_report.read_bytes()).headers["location"])
    for body in (client.get("/").text, client.get("/import").text, review.text):
        assert "http://" not in body
        assert "https://" not in body


# Import


def test_upload_goes_to_review_and_is_not_saved_yet(client, db, sample_report):
    resp = upload(client, sample_report.read_bytes())
    assert resp.status_code == 303
    assert resp.headers["location"].startswith("/import/")

    review = client.get(resp.headers["location"])
    assert review.status_code == 200
    assert "Check this report before saving" in review.text
    assert "Collected Mar 14, 2025" in review.text
    assert "26 results read from 2 pages." in review.text
    assert "GLUCOSE" in review.text
    assert "Save 26 results" in review.text

    # Nothing counts until it is saved.
    assert store.list_reports(db) == []
    assert "No reports yet" in client.get("/").text


def test_save_moves_report_into_the_list(client, db, sample_report):
    review_url = upload(client, sample_report.read_bytes()).headers["location"]
    resp = client.post(review_url + "/save", follow_redirects=False)
    assert resp.status_code == 303
    report_id = int(review_url.rsplit("/", 1)[1])
    assert resp.headers["location"] == f"/reports/{report_id}"

    saved = store.list_reports(db)
    assert len(saved) == 1
    assert saved[0].result_count == 26

    page = client.get("/reports").text
    assert "Mar 14, 2025" in page
    # Once saved, the review page is gone.
    assert client.get(review_url, follow_redirects=False).headers["location"] == "/reports"


def test_discard_removes_the_import(client, db, sample_report):
    review_url = upload(client, sample_report.read_bytes()).headers["location"]
    resp = client.post(review_url + "/discard", follow_redirects=False)
    assert resp.headers["location"] == "/"
    report_id = int(review_url.rsplit("/", 1)[1])
    assert store.get_report(db, report_id) is None


def test_discard_does_not_touch_saved_reports(client, db, sample_report):
    review_url = upload(client, sample_report.read_bytes()).headers["location"]
    client.post(review_url + "/save")
    client.post(review_url + "/discard")
    assert len(store.list_reports(db)) == 1


def test_same_pdf_twice(client, sample_report):
    data = sample_report.read_bytes()
    first = upload(client, data).headers["location"]
    # Still under review: back to the same review page.
    assert upload(client, data).headers["location"] == first

    client.post(first + "/save")
    again = upload(client, data)
    assert again.status_code == 400
    assert "already saved" in again.text


def test_rejects_files_that_are_not_pdfs(client):
    # A .csv is taken as a results file and told what one is (test_results_file.py).
    resp = upload(client, b"some notes\nnot a report\n", name="notes.txt")
    assert resp.status_code == 400
    assert "not a PDF" in resp.text


def test_rejects_damaged_pdf(client):
    resp = upload(client, b"%PDF-1.4\nthis is not really a pdf")
    assert resp.status_code == 400
    assert "could not be opened" in resp.text


def test_pdf_with_no_results(client):
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(72, 720, "Not a lab report")
    c.save()
    resp = upload(client, buf.getvalue())
    assert resp.status_code == 400
    assert "No results were found" in resp.text


def test_review_points_out_rows_to_check(client, db, sample_report):
    # An earlier saved report gave glucose in other units.
    earlier = Result(
        panel="P", test="GLUCOSE", value="5.1", value_num=5.1, unit="mmol/L",
        ref_range="3.6-5.5 mmol/L", lab_flag=None, out_of_range=False, loinc="2345-7",
    )
    store.save_report(db, Report(collected=date(2024, 3, 1), results=[earlier]), "earlier")
    db.commit()

    review = client.get(upload(client, sample_report.read_bytes()).headers["location"]).text
    assert "Unit changed from mmol/L" in review
    # Issue rows are listed before the rest.
    table = review.split("<tbody>", 1)[1]
    assert table.index("GLUCOSE") < table.index("CHOLESTEROL, TOTAL")


def test_review_names_tables_it_could_not_read(client, report_with_skipped_tables):
    review_url = upload(client, report_with_skipped_tables.read_bytes()).headers["location"]
    review = client.get(review_url).text
    assert "2 need a look." in review
    assert "Page 2 has a table the parser could not read (URINALYSIS, MICROSCOPIC)" in review
    assert "(CULTURE, URINE)" in review

    report_url = client.post(review_url + "/save", follow_redirects=False).headers["location"]
    report = client.get(report_url).text
    assert "2 tables on this report could not be read" in report


def test_clean_report_review_has_no_skipped_note(client, sample_report):
    review = client.get(upload(client, sample_report.read_bytes()).headers["location"]).text
    assert "could not read" not in review


def test_review_lists_rows_without_a_result(client, sample_report):
    review = client.get(upload(client, sample_report.read_bytes()).headers["location"]).text
    assert 'No result given for BUN/CREATININE RATIO ("SEE NOTE:")' in review
