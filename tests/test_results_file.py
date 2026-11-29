"""A results file: results written out by hand, for a draw with no report to read.

The values are made up: one draw from a report in a one-off layout, and an
older one kept only in a spreadsheet.
"""

from datetime import date

import pytest
from fastapi.testclient import TestClient

from labtracker import db as store
from labtracker import flowsheet, results_file, review, sample_data
from labtracker.app import app, get_conn
from labtracker.imports import UploadRejected, store_results_file
from labtracker.parser import Report, Result

FILE = b"""date,test,value,unit,range,flag,panel
2025-04-09,Sodium,138,mmol/L,136 - 144,,Chemistry
2025-04-09,Est GFR (CKD-EPI 2021),> 90,,>90.0,,Chemistry
2025-04-09,Vitamin D,24.5,ng/mL,30 - 100,L,Chemistry
2025-04-09,Ferritin,84,ng/mL,30 - 400,,Hematology

2005-09-13,Glucose,88,mg/dL,,,
2005-09-13,Total Cholesterol,243,,,,
"""
TODAY = date(2026, 11, 29)


@pytest.fixture
def client(db):
    app.dependency_overrides[get_conn] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def read(data: bytes, panels=None) -> list[Report]:
    return results_file.reports(results_file.lines(data, TODAY), panels)


# Reading the file


def test_one_report_per_date_oldest_first():
    old, new = read(FILE)
    assert (old.collected, new.collected) == (date(2005, 9, 13), date(2025, 4, 9))
    assert old.layout == new.layout == "results-file"
    assert [r.test for r in new.results] == [
        "Sodium", "Est GFR (CKD-EPI 2021)", "Vitamin D", "Ferritin",
    ]
    assert [r.test for r in old.results] == ["Glucose", "Total Cholesterol"]


def test_each_line_is_a_result_as_written():
    _, new = read(FILE)
    sodium, gfr, vitamin_d, _ = new.results
    assert (sodium.value, sodium.value_num, sodium.unit, sodium.ref_range, sodium.panel) == (
        "138", 138.0, "mmol/L", "136 - 144", "Chemistry",
    )
    assert sodium.loinc == "2951-2" and not sodium.out_of_range
    assert (gfr.value, gfr.value_num, gfr.value_cmp, gfr.unit, gfr.ref_range) == ("> 90", 90.0, ">", None, ">90.0")
    assert not gfr.out_of_range  # "> 90" is not below ">90.0"
    assert vitamin_d.out_of_range and vitamin_d.lab_flag == "L"  # the lab's flag, as the file gives it
    assert sodium.lab_flag is None
    assert {r.source for r in new.results} == {"manual"}


def test_nothing_is_filled_in_that_the_file_does_not_say():
    old, _ = read(FILE)
    glucose, cholesterol = old.results
    assert (glucose.unit, glucose.ref_range, glucose.out_of_range) == ("mg/dL", None, False)
    assert (cholesterol.unit, cholesterol.ref_range, cholesterol.panel) == (None, None, None)
    assert cholesterol.value_num == 243.0 and not cholesterol.out_of_range  # 243 with no range is not flagged


def test_a_line_with_no_panel_takes_the_panel_its_test_already_has():
    # By LOINC code where the name has one, else by name.
    old, new = read(FILE, {"2345-7": "COMPREHENSIVE METABOLIC PANEL", "2951-2": "OTHER"})
    assert old.results[0].panel == "COMPREHENSIVE METABOLIC PANEL"
    assert old.results[1].panel is None  # nothing saved has this test
    assert new.results[0].panel == "Chemistry"  # the file's own panel wins
    # Example Marker has no LOINC code, so it is known by its name.
    by_name = read(b"date,test,value\n2025-04-09,Example Marker,80\n", {"Example Marker": "Chemistry"})
    assert by_name[0].results[0].panel == "Chemistry"


def test_the_labs_flag_is_kept_when_the_file_gives_it():
    data = b"date,test,value,range,flag\n2025-04-09,TSH,5.1,,h\n2025-04-09,Sodium,150,136 - 144,\n"
    (report,) = read(data)
    tsh, sodium = report.results
    assert (tsh.lab_flag, tsh.out_of_range) == ("H", True)  # flagged by the lab, with no range to check
    assert (sodium.lab_flag, sodium.out_of_range) == (None, True)  # outside the range beside it


def test_leading_blank_lines_do_not_shift_the_line_numbers():
    with pytest.raises(results_file.Rejected) as e:
        read(b"\n\ndate,test,value\n2025-04-09,Sodium,140\n2025-04-09,,4.0\n")
    assert e.value.message == "Line 5 has no test."


def test_only_date_test_and_value_are_needed():
    (report,) = read(b"Date, Test ,VALUE\n2005-09-13,Glucose,88\n")
    (glucose,) = report.results
    assert (glucose.test, glucose.value, glucose.unit, glucose.ref_range) == ("Glucose", "88", None, None)


def test_columns_in_any_order_tabs_a_byte_order_mark_and_us_dates():
    data = "﻿value\ttest\tnotes\tdate\r\n88\tGlucose\tfasting\t9/13/2005\r\n".encode()
    assert results_file.detects(data)
    (report,) = read(data)
    assert report.collected == date(2005, 9, 13)
    assert [(r.test, r.value) for r in report.results] == [("Glucose", "88")]  # a column it doesn't know is ignored


def test_quoted_cells_may_hold_commas():
    (report,) = read(b'date,test,value,range\n2025-04-09,"Bilirubin, Total",0.9,"0.2-1.2"\n')
    assert [(r.test, r.ref_range) for r in report.results] == [("Bilirubin, Total", "0.2-1.2")]


def test_a_note_in_place_of_a_value_is_kept_as_a_note():
    (report,) = read(b"date,test,value\n2025-04-09,Zinc,IN PROGRESS\n2025-04-09,Sodium,140\n")
    assert [r.test for r in report.results] == ["Sodium"]
    assert [(n.test, n.text) for n in report.not_reported] == [("Zinc", "IN PROGRESS")]


def test_told_apart_from_other_uploads():
    assert results_file.detects(FILE)
    assert not results_file.detects(b"%PDF-1.4 ...")
    assert not results_file.detects(b"PK\x03\x04")
    assert not results_file.detects(b"")
    assert not results_file.detects(b"name,amount\nrent,1200\n")


@pytest.mark.parametrize(
    "data, message",
    [
        (b"date,test\n2025-04-09,Sodium\n", "This one has no value column."),
        (b"test,result\nSodium,140\n", "This one has no date or value column."),
        (b"date,test,value\n", "has its column names but no results under them"),
        (b"date,test,value\n\n , ,\n", "has its column names but no results under them"),
        (b"date,test,value\n2025-04-09,Sodium,140\n2025-04-09,,4.0\n", "Line 3 has no test."),
        (b"date,test,value\n2025-04-09,Sodium,\n", "Line 2 has no value."),
        (b"date,test,value\n,Sodium,140\n", "Line 2 has no date."),
        (b"date,test,value\nApril 9,Sodium,140\n", "Line 2: the date isn't one. Write it as 2025-04-09 or 4/9/2025."),
        (b"date,test,value\n2025-02-30,Sodium,140\n", "Line 2: the date isn't one."),
        (b"date,test,value\n2026-11-30,Sodium,140\n", "Line 2: the date is in the future."),
        (b"date,test,value\n2025-04-09," + b"x" * 121 + b",140\n", "Line 2: the test is longer than 120 characters."),
        (b"date,test,value\n2025-04-09,Sodium,140\n\xff\xfe\n", "isn't plain text"),
        (b"date,test,value,flag\n2025-04-09,Sodium,140,low\n", "Line 2: the flag isn't one. Write H, L, HH, LL or A"),
        (b"date,test,value\n2025-04-09," + b"x" * 140000 + b",1\n", "Line 2 can't be read as CSV."),
    ],
)
def test_a_file_that_cannot_be_read_says_which_line_and_why(data, message):
    with pytest.raises(results_file.Rejected) as e:
        read(data)
    assert message in e.value.message


def test_messages_never_repeat_a_value():
    with pytest.raises(results_file.Rejected) as e:
        read(b"date,test,value\nnot-a-date,Secret Test,987.6\n")
    assert "Secret" not in e.value.message and "987.6" not in e.value.message and "not-a-date" not in e.value.message


def test_limits(monkeypatch):
    monkeypatch.setattr(results_file, "MAX_ROWS", 2)
    with pytest.raises(results_file.Rejected, match="up to 2 results"):
        read(b"date,test,value\n" + b"2025-04-09,Sodium,140\n" * 3)
    monkeypatch.setattr(results_file, "MAX_BYTES", 40)
    with pytest.raises(results_file.Rejected, match="over 1 MB"):
        read(FILE)


def test_the_same_draw_written_again_has_the_same_key():
    a = [results_file.key(r) for r in read(FILE)]
    b = [results_file.key(r) for r in read(FILE.replace(b"\n", b"\r\n"))]
    c = [results_file.key(r) for r in read(FILE.replace(b"243", b"234"))]
    assert a == b and a[1] == c[1] and a[0] != c[0]
    assert all(k.startswith("manual:") for k in a)


# Storing it


def test_each_date_is_stored_for_review(db):
    outcome = store_results_file(db, FILE)
    assert (outcome.days, outcome.waiting, outcome.saved) == (2, [], 0)
    old, new = (store.get_report(db, i) for i in outcome.new)
    assert (old.collected_on, new.collected_on) == (date(2005, 9, 13), date(2025, 4, 9))
    assert (old.status, new.status) == ("pending", "pending")
    assert old.by_hand and new.by_hand and not new.scanned
    assert (new.result_count, new.flagged_count, new.page_count) == (4, 1, None)
    rows = store.report_results(db, new.id)
    assert {(r.source, r.confirmed) for r in rows} == {("manual", True)}
    assert [r.computed_flag for r in rows] == [None, None, "L", None]


def test_uploading_it_again_adds_nothing(db):
    first = store_results_file(db, FILE)
    again = store_results_file(db, FILE)
    assert (again.new, again.waiting, again.saved) == ([], first.new, 0)
    for rid in first.new:
        store.mark_saved(db, rid)
    later = store_results_file(db, FILE)
    assert (later.new, later.waiting, later.saved) == ([], [], 2)


def test_a_corrected_draw_comes_in_beside_the_first(db):
    first = store_results_file(db, FILE)
    fixed = store_results_file(db, FILE.replace(b"243", b"234"))
    assert len(fixed.new) == 1 and fixed.waiting == [first.new[1]]
    assert store.get_report(db, fixed.new[0]).collected_on == date(2005, 9, 13)


def test_a_bad_file_is_refused_and_nothing_is_stored(db):
    with pytest.raises(UploadRejected) as e:
        store_results_file(db, b"date,test,value\n2025-04-09,Sodium,140\n2025-04-09,,4.0\n")
    assert (e.value.message, e.value.status_code) == ("Line 3 has no test.", 400)
    assert store.pending_reports(db) == []


def test_a_line_joins_its_tests_panel_from_saved_reports(db):
    sample_data.load(db)
    (rid,) = store_results_file(db, b"date,test,value\n2005-09-13,Glucose,88\n2005-09-13,Vitamin D,24.5\n").new
    glucose, vitamin_d = store.report_results(db, rid)
    assert glucose.loinc == "2345-7" and glucose.panel == "COMPREHENSIVE METABOLIC PANEL"
    assert vitamin_d.panel is None


def test_a_draw_by_hand_is_marked_in_the_grid(db):
    sample_data.load(db)
    (rid,) = store_results_file(db, b"date,test,value,unit\n2005-09-13,Glucose,88,mg/dL\n").new
    store.mark_saved(db, rid)
    fs = flowsheet.build(db)
    assert [c.by_hand for c in fs.columns] == [True] + [False] * 6
    glucose = flowsheet.find_row(fs, "2345-7")
    assert glucose.cells[0].value == "88"
    assert flowsheet.cell_title(glucose, glucose.cells[0], fs.columns[0]).endswith("entered by hand")


# What the review says


def stored(source="manual", unit=None, loinc="2345-7"):
    return store.StoredResult(
        id=1, report_id=1, position=0, page=None, panel=None, test="Glucose", loinc=loinc, value="88",
        value_num=None, unit=unit, ref_range=None, lab_flag=None, computed_flag=None, source=source,
        confirmed=True,
    )


def test_review_asks_about_a_value_with_no_unit():
    (issue,) = review.row_issues(stored(), None, known_unit="mg/dL")
    assert issue.label == "No unit given"
    assert "other readings are in mg/dL" in issue.detail
    assert review.row_issues(stored(unit="mg/dL"), None, known_unit="mg/dL") == []
    assert review.row_issues(stored(), None, known_unit=None) == []  # a test with no saved unit to go by
    assert review.row_issues(stored(source="parser"), None, known_unit="mg/dL") == []  # a lab's own report


def test_known_units_are_each_tests_latest_saved_unit(db):
    def rep(day, unit, sha, status="saved"):
        r = Result(panel="P", test="GLUCOSE", value="5", value_num=5.0, unit=unit, ref_range=None,
                   lab_flag=None, out_of_range=False, loinc="2345-7")
        store.save_report(db, Report(collected=day, results=[r]), sha, status=status)

    rep(date(2024, 1, 1), "mg/dL", "k1")
    rep(date(2025, 1, 1), "mmol/L", "k2")
    rep(date(2026, 1, 1), "g/L", "k3", status="pending")
    assert store.known_units(db) == {"2345-7": "mmol/L"}


# The pages


def page_upload(client, data: bytes, name="results.csv"):
    return client.post("/import", files={"file": (name, data, "text/csv")}, follow_redirects=False)


def test_page_lists_the_draws_to_check(client):
    resp = page_upload(client, FILE)
    assert resp.status_code == 200
    assert "<h1 class=\"ttl\">Results file</h1>" in resp.text
    assert "Results on 2 days: 2 new." in resp.text
    assert resp.text.count('<a href="/import/') == 2
    assert "Kaiser" not in resp.text


def test_one_draw_goes_straight_to_its_review(client, db):
    resp = page_upload(client, b"date,test,value,unit\n2005-09-13,Glucose,88,mg/dL\n")
    assert resp.status_code == 303
    (pending,) = store.pending_reports(db)
    assert resp.headers["location"] == f"/import/{pending.id}"


def test_review_says_the_results_came_from_a_file(client, db):
    sample_data.load(db)
    db.commit()
    page_upload(client, b"date,test,value\n2005-09-13,Glucose,88\n2005-09-13,Example Marker,80\n")
    (pending,) = store.pending_reports(db)
    body = client.get(f"/import/{pending.id}").text
    assert "Check this draw before saving" in body
    assert "entered by hand" in body
    assert "<b>2 results in the file." in body
    assert "No unit given" in body and "No LOINC code" in body
    assert "<th class=\"n\">Page</th>" not in body  # a file has no pages
    assert "results read" not in body


def test_saved_draw_is_marked_entered_by_hand(client, db):
    page_upload(client, b"date,test,value,unit\n2005-09-13,Glucose,88,mg/dL\n")
    (pending,) = store.pending_reports(db)
    resp = client.post(f"/import/{pending.id}/save", follow_redirects=False)
    assert resp.headers["location"] == f"/reports/{pending.id}"
    assert "entered by hand" in client.get(f"/reports/{pending.id}").text
    assert '<span class="aside">entered by hand</span>' in client.get("/reports").text
    assert '<span class="scan">by hand</span>' in client.get("/").text
    assert '<span class="aside">entered by hand</span>' in client.get("/tests/2345-7").text


def test_page_shows_why_a_file_was_refused(client, db):
    resp = page_upload(client, b"date,test,value\n2025-04-09,Sodium,\n")
    assert resp.status_code == 400
    assert "Line 2 has no value." in resp.text
    assert store.pending_reports(db) == []


def test_a_csv_that_is_not_a_results_file_is_told_what_one_is(client, db):
    resp = page_upload(client, b"name,amount\nrent,1200\n", name="budget.csv")
    assert resp.status_code == 400
    assert "A results file starts with a line naming its columns" in resp.text
    assert "not a PDF" not in resp.text


def test_review_words_a_missing_flag_as_the_files(db):
    (issue,) = review.row_issues(
        store.StoredResult(**{**stored(unit="mg/dL").__dict__, "computed_flag": "L"}), None
    )
    assert issue.detail.startswith("The file gives no lab flag")


def test_page_says_when_every_draw_is_already_saved(client, db):
    for rid in store_results_file(db, FILE).new:
        store.mark_saved(db, rid)
    resp = page_upload(client, FILE)
    assert "Nothing new" in resp.text and "2 already saved" in resp.text


def test_import_page_says_what_a_results_file_is(client):
    body = client.get("/import").text
    assert "date,test,value,unit,range,flag,panel" in body
    assert ".csv" in body


# The API


def api_upload(client, data: bytes, path="/api/v1/results-files"):
    return client.post(path, files={"file": ("results.csv", data, "text/csv")})


def test_api_upload(client):
    resp = api_upload(client, FILE)
    assert resp.status_code == 201
    body = resp.json()
    assert (body["days"], body["waiting"], body["already_saved"]) == (2, [], 0)
    assert [r["collected_on"] for r in body["new"]] == ["2005-09-13", "2025-04-09"]
    assert {(r["status"], r["by_hand"]) for r in body["new"]} == {("pending", True)}
    rows = client.get(f"/api/v1/imports/{body['new'][1]['id']}/results").json()["results"]
    assert {r["source"] for r in rows} == {"manual"}

    again = api_upload(client, FILE).json()
    assert again["new"] == [] and again["waiting"] == [r["id"] for r in body["new"]]


def test_api_refuses_a_bad_file(client):
    resp = api_upload(client, b"date,test,value\n2025-04-09,Sodium,\n")
    assert resp.status_code == 400
    assert resp.json() == {"detail": "Line 2 has no value."}
    assert api_upload(client, b"%PDF-1.4").status_code == 400


def test_pdf_endpoint_points_a_results_file_elsewhere(client):
    resp = api_upload(client, FILE, path="/api/v1/imports")
    assert resp.status_code == 400
    assert "/api/v1/results-files" in resp.json()["detail"]


def test_results_files_do_not_exist_in_the_demo(client, monkeypatch):
    monkeypatch.setenv("LABTRACKER_DEMO", "1")
    assert api_upload(client, FILE).status_code == 404
    assert page_upload(client, FILE).status_code == 404
