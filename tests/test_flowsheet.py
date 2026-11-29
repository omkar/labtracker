from datetime import date

import pytest
from fastapi.testclient import TestClient

from labtracker import charts, flowsheet, sample_data
from labtracker.app import app, get_conn


@pytest.fixture
def loaded(db):
    ids = sample_data.load(db)
    db.commit()
    return ids


@pytest.fixture
def client(db):
    app.dependency_overrides[get_conn] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def row(fs, name):
    return next(r for r in fs.rows if r.name == name)


def test_no_reports_no_flowsheet(db):
    assert flowsheet.build(db) is None


def test_columns_oldest_to_newest(db, loaded):
    fs = flowsheet.build(db)
    assert [c.collected_on for c in fs.columns] == sample_data.DATES
    assert fs.latest.collected_on == date(2026, 11, 12)


def test_rows_follow_newest_report_order(db, loaded):
    fs = flowsheet.build(db)
    assert fs.rows[0].name == "CHOLESTEROL, TOTAL"
    assert fs.panel_names()[:3] == [sample_data.LIPID, sample_data.CMP, sample_data.CBC]


def test_missing_tests_are_gaps(db, loaded):
    a1c = row(flowsheet.build(db), "HEMOGLOBIN A1c")
    assert a1c.cells[1] is None and a1c.cells[4] is None
    assert a1c.cells[5].value == "5.7"


def test_each_value_judged_against_its_own_range(db, loaded):
    fs = flowsheet.build(db)
    creat = row(fs, "CREATININE")
    assert creat.cells[0].ref_range == "0.70-1.33 mg/dL"
    assert creat.cells[5].ref_range == "0.60-1.29 mg/dL"
    assert creat.range_changed_on == date(2025, 3, 11)
    assert row(fs, "GLUCOSE").range_changed_on is None


def test_latest_flagged(db, loaded):
    fs = flowsheet.build(db)
    names = {r.name for r in fs.latest_flagged()}
    assert names == {
        "CHOLESTEROL, TOTAL", "TRIGLYCERIDES", "LDL-CHOLESTEROL", "GLUCOSE",
        "HEMOGLOBIN A1c", "VITAMIN D,25-OH,TOTAL,IA",
    }
    # Triglycerides has no lab flag on the latest report; our check catches it.
    assert row(fs, "TRIGLYCERIDES").cells[5].flag == "H"
    assert fs.latest_count() == 22


def test_filters(db, loaded):
    fs = flowsheet.build(db)
    out = fs.panels(show="out")
    assert sum(len(p.rows) for p in out) == 6
    cbc = fs.panels(panel=sample_data.CBC)
    assert [p.name for p in cbc] == [sample_data.CBC]
    found = fs.panels(query="hdl")
    assert [r.name for p in found for r in p.rows] == ["HDL CHOLESTEROL", "CHOL/HDLC RATIO"]
    assert fs.panels(query="2345-7")[0].rows[0].name == "GLUCOSE"


def test_unconfirmed_rows_stay_out(db, loaded):
    db.execute(
        "UPDATE results SET source = 'claude', confirmed = false"
        " WHERE test = 'GLUCOSE' AND report_id = %s",
        (loaded[-1],),
    )
    glucose = row(flowsheet.build(db), "GLUCOSE")
    assert glucose.cells[5] is None


def test_text_results(db, loaded):
    urine = row(flowsheet.build(db), "GLUCOSE, URINE")
    assert urine.text
    assert all(c.flag is None for c in urine.cells)
    assert "stroke-dasharray" in charts.sparkline(urine, flowsheet.build(db).columns)


def test_sparkline_marks_latest_out_of_range_point(db, loaded):
    fs = flowsheet.build(db)
    svg = charts.sparkline(row(fs, "LDL-CHOLESTEROL"), fs.columns)
    assert svg.startswith("<svg") and svg.endswith("</svg>")
    assert 'r="3" fill="var(--flag)"' in svg
    svg = charts.sparkline(row(fs, "SODIUM"), fs.columns)
    assert 'r="3" fill="var(--ink)"' in svg


def test_results_page(client, loaded):
    body = client.get("/").text
    assert "Latest report, Nov 12, 2026" in body
    assert "6 of 22 results outside range" in body
    assert "22 tests · 6 reports, Mar &#39;24 to Nov &#39;26" in body
    assert "changed Mar &#39;25" in body
    assert body.count('<tr class="row">') == 22


def test_results_page_filter(client, loaded):
    body = client.get("/", params={"show": "out"}).text
    assert body.count('<tr class="row">') == 6
    assert 'value="out" class="on"' in body
    body = client.get("/", params={"q": "nothing like this"}).text
    assert "No tests match." in body
