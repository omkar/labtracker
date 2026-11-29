"""Importing a scanned report: OCR'd values count only once a person confirms them."""

import re
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from labtracker import db as store
from labtracker import flowsheet, ocr
from labtracker.app import app, get_conn
from labtracker.parser import Report, Result
from labtracker.review import row_issues

FIXTURES = Path(__file__).parent / "fixtures"
# The collection date of scanned_report(), ticked as matching the scan.
DATE_OK = {"collected": "2011-03-14", "confirm_date": "1"}


def ocr_result(test, value, ref_range, check=None, loinc=None):
    try:
        num = float(value)
    except ValueError:
        num = None
    r = Result(
        panel="PANEL", test=test, value=value, value_num=num, unit=None,
        ref_range=ref_range, lab_flag=None, out_of_range=False, loinc=loinc, page=1,
    )
    r.source, r.check = "ocr", check
    return r


def scanned_report():
    return Report(
        collected=date(2011, 3, 14),
        pages=1,
        layout="quest-scan",
        results=[
            ocr_result("GLUCOSE", "92", "65-99 mg/dL", loinc="2345-7"),
            ocr_result("AST", "a", "10-40 U/L", check="the value isn't a number or a known word"),
            ocr_result("ALT", "44", "9-60 U/L"),
        ],
    )


@pytest.fixture
def client(db):
    app.dependency_overrides[get_conn] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def test_ocr_results_are_stored_unconfirmed(db):
    report_id = store.save_report(db, scanned_report(), "a" * 64, status="pending")
    rows = store.report_results(db, report_id)
    assert {(r.test, r.source, r.confirmed) for r in rows} == {
        ("GLUCOSE", "ocr", False), ("AST", "ocr", False), ("ALT", "ocr", False),
    }
    assert rows[1].ocr_check == "the value isn't a number or a known word"


def test_confirming_sets_the_checked_value_and_its_flag(db):
    report_id = store.save_report(db, scanned_report(), "b" * 64, status="pending")
    ids = {r.test: r.id for r in store.report_results(db, report_id)}
    confirmed = store.confirm_ocr(db, report_id, {ids["GLUCOSE"]: "92", ids["AST"]: " 47 "})
    assert confirmed == 2
    rows = {r.test: r for r in store.report_results(db, report_id)}
    assert rows["AST"].value == "47" and float(rows["AST"].value_num) == 47
    assert rows["AST"].computed_flag == "H"  # recomputed against 10-40
    assert rows["AST"].confirmed and rows["GLUCOSE"].confirmed
    assert not rows["ALT"].confirmed


def test_confirm_ignores_blanks_other_reports_and_saved_reports(db):
    report_id = store.save_report(db, scanned_report(), "c" * 64, status="pending")
    other_id = store.save_report(db, scanned_report(), "d" * 64, status="saved")
    ids = {r.test: r.id for r in store.report_results(db, report_id)}
    other = store.report_results(db, other_id)[0]
    assert store.confirm_ocr(db, report_id, {ids["GLUCOSE"]: "  ", other.id: "90"}) == 0
    assert store.confirm_ocr(db, other_id, {other.id: "90"}) == 0


def test_unconfirmed_results_stay_out_of_the_results(db):
    report_id = store.save_report(db, scanned_report(), "e" * 64, status="pending")
    ids = {r.test: r.id for r in store.report_results(db, report_id)}
    store.confirm_ocr(db, report_id, {ids["GLUCOSE"]: "92"})
    store.mark_saved(db, report_id)
    fs = flowsheet.build(db)
    assert [row.name for row in fs.rows] == ["GLUCOSE"]
    assert store.get_report(db, report_id).result_count == 1


def test_review_says_why_a_scanned_row_needs_a_look(db):
    report_id = store.save_report(db, scanned_report(), "f" * 64, status="pending")
    rows = {r.test: r for r in store.report_results(db, report_id)}
    assert [i.label for i in row_issues(rows["AST"], None)][0] == "May be misread"
    assert "isn't a number" in row_issues(rows["AST"], None)[0].detail
    assert [i.label for i in row_issues(rows["GLUCOSE"], None)] == ["Read from a scan"]


def test_review_page_asks_to_tick_each_scanned_value(client, db):
    report_id = store.save_report(db, scanned_report(), "g" * 64, status="pending")
    db.commit()
    page = client.get(f"/import/{report_id}").text
    assert "This PDF is a picture of a page, so it was read with OCR" in page
    assert "3 results read, 1 may be misread" in page
    # One tick per row, and no way to confirm them all at once.
    assert page.count('name="confirm"') == 3
    assert "all" not in re.sub(r"<[^>]+>", " ", page.split('id="save-form"')[1]).split()
    assert "Save checked rows" in page


def test_saving_keeps_only_the_ticked_values(client, db):
    report_id = store.save_report(db, scanned_report(), "h" * 64, status="pending")
    db.commit()
    ids = {r.test: r.id for r in store.report_results(db, report_id)}
    resp = client.post(
        f"/import/{report_id}/save",
        data={"confirm": [str(ids["AST"]), "junk"], f"value_{ids['AST']}": "27", **DATE_OK},
        follow_redirects=False,
    )
    assert resp.headers["location"] == f"/reports/{report_id}"
    rows = {r.test: r for r in store.report_results(db, report_id)}
    assert rows["AST"].confirmed and rows["AST"].value == "27"
    assert not rows["GLUCOSE"].confirmed
    assert "AST" in client.get(f"/reports/{report_id}").text


def test_saving_with_nothing_ticked_saves_nothing(client, db):
    report_id = store.save_report(db, scanned_report(), "i" * 64, status="pending")
    db.commit()
    resp = client.post(f"/import/{report_id}/save", data={}, follow_redirects=False)
    assert resp.headers["location"] == f"/import/{report_id}?nothing_ticked=1"
    assert store.get_report(db, report_id).status == "pending"
    assert "Nothing was saved" in client.get(resp.headers["location"]).text


def test_upload_of_a_scan_without_tesseract(client, monkeypatch):
    def no_ocr(pdf):
        raise ocr.OcrUnavailable("tesseract is not installed")

    monkeypatch.setattr(ocr, "read_pdf", no_ocr)
    resp = client.post(
        "/import",
        files={"file": ("scan.pdf", (FIXTURES / "scan_labcorp.pdf").read_bytes(), "application/pdf")},
    )
    assert resp.status_code == 400
    assert "This PDF is a scan" in resp.text


@pytest.mark.skipif(not ocr.available(), reason="tesseract is not installed")
def test_upload_of_a_scan(client, db):
    resp = client.post(
        "/import",
        files={"file": ("scan.pdf", (FIXTURES / "scan_labcorp.pdf").read_bytes(), "application/pdf")},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    report_id = int(resp.headers["location"].rsplit("/", 1)[1])
    report = store.get_report(db, report_id)
    assert report.collected_on == date(2012, 10, 23)
    assert all(r.source == "ocr" and not r.confirmed for r in store.report_results(db, report_id))


def test_api_shows_scanned_rows_with_their_check(client, db):
    report_id = store.save_report(db, scanned_report(), "j" * 64, status="pending")
    db.commit()
    rows = client.get(f"/api/v1/imports/{report_id}/results").json()["results"]
    ast = next(r for r in rows if r["test"] == "AST")
    assert ast["source"] == "ocr" and ast["confirmed"] is False
    assert ast["ocr_check"] == "the value isn't a number or a known word"
    assert ast["issues"][0]["label"] == "May be misread"


def test_api_upload_of_a_scan_without_tesseract(client, monkeypatch):
    def no_ocr(pdf):
        raise ocr.OcrUnavailable("tesseract is not installed")

    monkeypatch.setattr(ocr, "read_pdf", no_ocr)
    resp = client.post(
        "/api/v1/imports",
        files={"file": ("scan.pdf", (FIXTURES / "scan_labcorp.pdf").read_bytes(), "application/pdf")},
    )
    assert resp.status_code == 503
    assert resp.json()["detail"].startswith("This PDF is a scan")


def lost_sign_report():
    """A CRP whose "<0.80 mg/dL" lost its "<" to OCR, as on a real 2010 fax."""
    return Report(
        collected=date(2010, 11, 4), pages=1, layout="quest-scan",
        results=[ocr_result("C-REACTIVE PROTEIN", "0.14", "0.80 mg/dL",
                            check="the range is a single number with no < or >")],
    )


def test_confirming_can_correct_the_range(db):
    report_id = store.save_report(db, lost_sign_report(), "k" * 64, status="pending")
    [crp] = store.report_results(db, report_id)
    assert crp.computed_flag == "A"  # 0.14 doesn't match the text "0.80 mg/dL"
    store.confirm_ocr(db, report_id, {crp.id: "0.14"}, {crp.id: " <0.80 mg/dL "})
    [crp] = store.report_results(db, report_id)
    assert (crp.ref_range, crp.unit, crp.computed_flag) == ("<0.80 mg/dL", "mg/dL", None)
    assert crp.confirmed


def test_a_range_for_an_unticked_row_is_ignored(db):
    report_id = store.save_report(db, scanned_report(), "l" * 64, status="pending")
    ids = {r.test: r.id for r in store.report_results(db, report_id)}
    store.confirm_ocr(db, report_id, {ids["GLUCOSE"]: "92"}, {ids["ALT"]: "1-2 U/L", ids["GLUCOSE"]: ""})
    rows = {r.test: r for r in store.report_results(db, report_id)}
    assert rows["ALT"].ref_range == "9-60 U/L" and not rows["ALT"].confirmed
    # A range cleared by the person means the row has no range.
    assert rows["GLUCOSE"].ref_range is None and rows["GLUCOSE"].computed_flag is None


def test_review_page_lets_each_scanned_range_be_corrected(client, db):
    report_id = store.save_report(db, scanned_report(), "m" * 64, status="pending")
    db.commit()
    page = client.get(f"/import/{report_id}").text
    assert page.count('name="range_') == 3
    assert 'value="65-99 mg/dL"' in page


def test_saving_keeps_a_corrected_range(client, db):
    report_id = store.save_report(db, lost_sign_report(), "n" * 64, status="pending")
    db.commit()
    [crp] = store.report_results(db, report_id)
    client.post(
        f"/import/{report_id}/save",
        data={"confirm": [str(crp.id)], f"value_{crp.id}": "0.14",
              f"range_{crp.id}": "<0.80 mg/dL", **DATE_OK},
        follow_redirects=False,
    )
    [crp] = store.report_results(db, report_id)
    assert (crp.ref_range, crp.computed_flag, crp.confirmed) == ("<0.80 mg/dL", None, True)


def test_api_save_can_correct_a_scanned_range(client, db):
    report_id = store.save_report(db, lost_sign_report(), "o" * 64, status="pending")
    db.commit()
    [crp] = store.report_results(db, report_id)
    resp = client.post(
        f"/api/v1/imports/{report_id}/save",
        json={"confirm": {str(crp.id): "0.14"}, "ranges": {str(crp.id): "<0.80 mg/dL"}},
    )
    assert resp.status_code == 200
    [crp] = store.report_results(db, report_id)
    assert (crp.ref_range, crp.unit, crp.computed_flag) == ("<0.80 mg/dL", "mg/dL", None)


# --- The printed line beside each scanned row --------------------------------


def a_strip(width=300):
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("L", (width, ocr.STRIP_HEIGHT), 255).save(buf, format="PNG")
    return ocr.Strip(buf.getvalue(), width, ocr.STRIP_HEIGHT)


def report_with_strips():
    report = scanned_report()
    for i, r in enumerate(report.results[:2]):
        r.box = (50.0, 100.0 + 12 * i, 440.0, 113.0 + 12 * i)
        r.strip = a_strip(300 + i)
    return report


def test_a_scanned_rows_strip_is_kept_with_it(db):
    report_id = store.save_report(db, report_with_strips(), "s" * 64, status="pending")
    rows = {r.test: r for r in store.report_results(db, report_id)}
    ast = rows["AST"]
    assert (ast.strip_width, ast.strip_height) == (301, ocr.STRIP_HEIGHT)
    assert store.strip_png(db, ast.strip_id) == a_strip(301).png
    assert rows["ALT"].strip_id is None
    box = db.execute(
        "SELECT page, x0, top, x1, bottom FROM scan_strips WHERE id = %s", (ast.strip_id,)
    ).fetchone()
    assert box == {"page": 1, "x0": 50.0, "top": 112.0, "x1": 440.0, "bottom": 125.0}
    # Discarding the import takes its strips with it.
    store.delete_report(db, report_id)
    assert store.strip_png(db, ast.strip_id) is None


def test_review_shows_the_printed_line_beside_each_scanned_row(client, db):
    report_id = store.save_report(db, report_with_strips(), "t" * 64, status="pending")
    db.commit()
    ids = {r.test: r.strip_id for r in store.report_results(db, report_id)}
    page = client.get(f"/import/{report_id}").text
    # Shown at half its pixel size, so it is sharp on a dense screen; once per layout.
    tag = f'<img class="strip" src="/strips/{ids["GLUCOSE"]}.png" width="150" height="18"'
    assert page.count(tag) == 1
    assert page.count('class="strip"') == 2


def test_a_strip_is_served_as_a_picture(client, db):
    report_id = store.save_report(db, report_with_strips(), "u" * 64, status="pending")
    db.commit()
    strip_id = store.report_results(db, report_id)[0].strip_id
    resp = client.get(f"/strips/{strip_id}.png")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/png"
    assert resp.content == a_strip(300).png
    assert client.get("/strips/0.png").status_code == 404


def test_api_gives_each_scanned_rows_strip(client, db):
    report_id = store.save_report(db, report_with_strips(), "v" * 64, status="pending")
    db.commit()
    rows = {r["test"]: r for r in client.get(f"/api/v1/imports/{report_id}/results").json()["results"]}
    strip_id = next(r.strip_id for r in store.report_results(db, report_id) if r.test == "GLUCOSE")
    assert rows["GLUCOSE"]["strip_url"] == f"/strips/{strip_id}.png"
    assert rows["ALT"]["strip_url"] is None



# --- The check screen ----------------------------------------------------------


def test_scanned_rows_stay_in_printed_order(client, db):
    # AST needs a look, and still stays between GLUCOSE and ALT, as printed.
    report_id = store.save_report(db, scanned_report(), "w" * 64, status="pending")
    db.commit()
    page = client.get(f"/import/{report_id}").text
    assert page.index("GLUCOSE") < page.index(">AST") < page.index("ALT")


def test_the_collection_date_is_the_first_row_to_check(client, db):
    report = report_with_strips()
    report.collected_at = (1, (60.0, 40.0, 140.0, 53.0))
    report.collected_strip = a_strip(280)
    report_id = store.save_report(db, report, "x" * 64, status="pending")
    db.commit()
    page = client.get(f"/import/{report_id}").text
    date_strip = store.date_strip(db, report_id)
    assert (date_strip.width, date_strip.height) == (280, ocr.STRIP_HEIGHT)
    first_row = page.index('name="confirm"')
    assert page.index(f'src="/strips/{date_strip.id}.png" width="140"') < first_row
    assert page.index('name="collected" value="2011-03-14"') < first_row
    assert page.index('name="confirm_date"') < first_row


def test_a_value_that_is_not_a_number_cannot_be_ticked_until_fixed(client, db):
    report_id = store.save_report(db, scanned_report(), "y" * 64, status="pending")
    db.commit()
    ids = {r.test: r.id for r in store.report_results(db, report_id)}
    page = client.get(f"/import/{report_id}").text
    ticks = {m[1]: m[0] for m in re.findall(r'(<input[^>]*name="confirm" value="(\d+)"[^>]*>)', page)}
    assert "disabled" in ticks[str(ids["AST"])]  # read as "a"
    assert "disabled" not in ticks[str(ids["GLUCOSE"])]
    # The page re-enables it once the value reads as one.
    assert "/static/scan_check.js" in page


def test_saving_needs_the_collection_date_ticked(client, db):
    report_id = store.save_report(db, scanned_report(), "z" * 64, status="pending")
    db.commit()
    ids = {r.test: r.id for r in store.report_results(db, report_id)}
    resp = client.post(
        f"/import/{report_id}/save",
        data={"confirm": [str(ids["GLUCOSE"])], f"value_{ids['GLUCOSE']}": "92",
              "collected": "2011-03-14"},
        follow_redirects=False,
    )
    assert resp.headers["location"] == f"/import/{report_id}?date_unticked=1"
    assert store.get_report(db, report_id).status == "pending"
    assert not any(r.confirmed for r in store.report_results(db, report_id))
    assert "tick the collection date" in client.get(resp.headers["location"]).text


def test_saving_can_correct_the_collection_date(client, db):
    report_id = store.save_report(db, scanned_report(), "A" * 64, status="pending")
    db.commit()
    ids = {r.test: r.id for r in store.report_results(db, report_id)}
    client.post(
        f"/import/{report_id}/save",
        data={"confirm": [str(ids["GLUCOSE"])], f"value_{ids['GLUCOSE']}": "92",
              "collected": "2011-03-15", "confirm_date": "1"},
        follow_redirects=False,
    )
    report = store.get_report(db, report_id)
    assert (report.status, report.collected_on) == ("saved", date(2011, 3, 15))


@pytest.mark.parametrize("collected", ["", "03/15/2011", "2011-02-30"])
def test_a_collection_date_that_is_not_a_date_is_refused(client, db, collected):
    report_id = store.save_report(db, scanned_report(), "B" * 64, status="pending")
    db.commit()
    ids = {r.test: r.id for r in store.report_results(db, report_id)}
    resp = client.post(
        f"/import/{report_id}/save",
        data={"confirm": [str(ids["GLUCOSE"])], f"value_{ids['GLUCOSE']}": "92",
              "collected": collected, "confirm_date": "1"},
        follow_redirects=False,
    )
    assert resp.headers["location"] == f"/import/{report_id}?date_unticked=1"
    assert store.get_report(db, report_id).collected_on == date(2011, 3, 14)


def test_a_ticked_value_that_is_not_a_number_is_refused(client, db):
    # The page doesn't allow it; this is the server's own check.
    report_id = store.save_report(db, scanned_report(), "C" * 64, status="pending")
    db.commit()
    ids = {r.test: r.id for r in store.report_results(db, report_id)}
    resp = client.post(
        f"/import/{report_id}/save",
        data={"confirm": [str(ids["GLUCOSE"]), str(ids["AST"])],
              f"value_{ids['GLUCOSE']}": "92", f"value_{ids['AST']}": "2?", **DATE_OK},
        follow_redirects=False,
    )
    assert resp.headers["location"] == f"/import/{report_id}?unreadable={ids['AST']}"
    assert not any(r.confirmed for r in store.report_results(db, report_id))
    page = client.get(resp.headers["location"]).text
    assert "AST was not read as a number" in page


@pytest.mark.parametrize("value, readable", [
    ("92", True), ("<0.80", True), ("6.42", True), ("NEGATIVE", True), ("NONE SEEN", True),
    ("a", False), ("2?", False), ("", False), ("4.5.1", False),
])
def test_which_values_can_be_ticked(value, readable):
    from labtracker.readers import scan

    assert scan.readable(value) is readable


def test_text_reports_keep_the_review_they_had(client, db, sample_report):
    from labtracker.parser import parse_report

    report_id = store.save_report(db, parse_report(sample_report), "D" * 64, status="pending")
    db.commit()
    page = client.get(f"/import/{report_id}").text
    assert 'name="confirm"' not in page and 'name="collected"' not in page
    assert client.post(f"/import/{report_id}/save", follow_redirects=False).headers[
        "location"] == f"/reports/{report_id}"


def test_api_save_can_correct_the_collection_date(client, db):
    report_id = store.save_report(db, scanned_report(), "E" * 64, status="pending")
    db.commit()
    ids = {r.test: r.id for r in store.report_results(db, report_id)}
    resp = client.post(
        f"/api/v1/imports/{report_id}/save",
        json={"confirm": {str(ids["GLUCOSE"]): "92"}, "collected": "2011-03-15"},
    )
    assert resp.status_code == 200
    assert store.get_report(db, report_id).collected_on == date(2011, 3, 15)


# --- After saving: the report says it came from a scan, and what was left out ---


def save_scan(client, db, report, sha, ticked=("GLUCOSE",)):
    report_id = store.save_report(db, report, sha * 64, status="pending")
    db.commit()
    ids = {r.test: r.id for r in store.report_results(db, report_id)}
    values = {r.test: r.value for r in report.results}
    data = {"confirm": [str(ids[t]) for t in ticked], **DATE_OK}
    data.update({f"value_{ids[t]}": values[t] for t in ticked})
    resp = client.post(f"/import/{report_id}/save", data=data, follow_redirects=False)
    assert resp.headers["location"] == f"/reports/{report_id}"
    return report_id


def test_a_saved_scan_says_which_rows_were_left_out(client, db):
    report_id = save_scan(client, db, scanned_report(), "F")
    report = store.get_report(db, report_id)
    assert (report.scanned, report.left_out, report.result_count) == (True, 2, 1)
    page = client.get(f"/reports/{report_id}").text
    assert "scanned copy" in page
    assert "2 rows read from the scan were not ticked as matching it, so they are left out: AST, ALT." in page
    listing = client.get("/reports").text
    assert "2 left out" in listing


def test_a_fully_checked_scan_leaves_nothing_out(client, db):
    report = scanned_report()
    del report.results[1]  # AST, read as "a"
    report_id = save_scan(client, db, report, "G", ticked=("GLUCOSE", "ALT"))
    assert store.get_report(db, report_id).left_out == 0
    assert "left out" not in client.get(f"/reports/{report_id}").text


def test_text_reports_are_not_marked_as_scans(client, db, sample_report):
    from labtracker.parser import parse_report

    report_id = store.save_report(db, parse_report(sample_report), "H" * 64)
    db.commit()
    report = store.get_report(db, report_id)
    assert (report.scanned, report.left_out) == (False, 0)
    assert "scanned copy" not in client.get(f"/reports/{report_id}").text
    assert 'class="scan"' not in client.get("/").text


def test_a_scanned_draw_is_marked_in_the_flowsheet_and_in_history(client, db):
    save_scan(client, db, scanned_report(), "I")
    fs = flowsheet.build(db)
    assert [c.scanned for c in fs.columns] == [True]
    assert '<span class="scan">scan</span>' in client.get("/").text
    assert "scanned copy" in flowsheet.cell_title(fs.rows[0], fs.rows[0].cells[0], fs.columns[0])
    history = client.get("/tests/2345-7").text
    assert history.count("scanned copy") == 2  # the table and the phone list


def test_the_report_keeps_the_printed_lines(client, db):
    report = report_with_strips()
    report.collected_at = (1, (60.0, 40.0, 140.0, 53.0))
    report.collected_strip = a_strip(280)
    report_id = save_scan(client, db, report, "J")
    ids = {r.test: r.strip_id for r in store.report_results(db, report_id)}
    page = client.get(f"/reports/{report_id}").text
    # GLUCOSE was ticked: its line is on the report, in each layout.
    assert page.count(f'src="/strips/{ids["GLUCOSE"]}.png"') == 2
    assert f'src="/strips/{ids["AST"]}.png"' not in page  # left out
    assert f'src="/strips/{store.date_strip(db, report_id).id}.png"' in page


def test_api_says_a_report_was_scanned_and_what_was_left_out(client, db):
    report_id = save_scan(client, db, scanned_report(), "K")
    body = client.get(f"/api/v1/reports/{report_id}").json()
    assert (body["scanned"], body["left_out"]) == (True, 2)
