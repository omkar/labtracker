import re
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


def row(db, name):
    fs = flowsheet.build(db)
    return fs, next(r for r in fs.rows if r.name == name)


def test_change_keeps_printed_precision(db, loaded):
    _, creat = row(db, "CREATININE")
    assert flowsheet.change(creat, 5) == "−0.03"
    _, ldl = row(db, "LDL-CHOLESTEROL")
    assert flowsheet.change(ldl, 5) == "+18"
    assert flowsheet.change(ldl, 0) is None


def test_change_skips_missing_reports(db, loaded):
    _, a1c = row(db, "HEMOGLOBIN A1c")
    assert flowsheet.previous_index(a1c, 5) == 3
    assert flowsheet.change(a1c, 5) == "+0.1"


def test_flag_source_words(db, loaded):
    _, trig = row(db, "TRIGLYCERIDES")
    assert trig.cells[5].flag_source == "outside printed range, no lab flag"
    assert trig.cells[2].flag_source == "lab flag"
    assert trig.cells[0].flag_source == ""


def test_detail_chart_steps_the_range_band(db, loaded):
    fs, creat = row(db, "CREATININE")
    svg = charts.detail_chart(creat, fs.columns)
    assert svg.count('fill="var(--band)"') == 2
    assert "Range 0.60-1.29 mg/dL" in svg
    _, urine = row(db, "GLUCOSE, URINE")
    assert charts.detail_chart(urine, fs.columns) == ""


@pytest.mark.parametrize("narrow", [False, True])
def test_date_labels_never_overlap(narrow):
    # Two early draws, then five in one year: the 2023 labels would sit on top of each other.
    dates = [date(2010, 11, 4), date(2012, 10, 23), date(2023, 1, 10), date(2023, 3, 2),
             date(2023, 5, 20), date(2023, 7, 14), date(2023, 10, 3)]
    columns = [flowsheet.Column(report_id=i, collected_on=d) for i, d in enumerate(dates)]
    cell = flowsheet.Cell(value="1.0", value_num=1.0, unit="mg/L", ref_range="0.0-4.9", flag=None)
    test = flowsheet.TestRow(key="X", name="X", loinc=None, panel=None, cells=[cell] * len(dates))
    svg = charts.detail_chart(test, columns, narrow)
    labels = re.findall(r'<text x="([\d.]+)" y="\d+" text-anchor="middle"[^>]*>([^<]+)</text>', svg)
    xs = [float(x) for x, _ in labels]
    gap = charts.DATE_LABEL_GAP * (10.5 if narrow else 11.5)
    assert all(b - a >= gap for a, b in zip(xs, xs[1:], strict=False))
    assert labels[0][1] == "Nov &#39;10" and labels[-1][1] == "Oct &#39;23"  # the ends stay


def test_detail_page(client, loaded):
    body = client.get("/tests/13457-7").text
    assert "LDL-CHOLESTEROL" in body
    assert 'class="big out">131<' in body
    assert "+18</span> since Feb 17, 2026" in body
    assert "6 of 6 reports" in body
    assert body.count("<svg") >= 2


def test_detail_page_by_name_when_no_loinc(client, loaded):
    resp = client.get("/tests/GLUCOSE%2C%20URINE")
    assert resp.status_code == 200
    assert "NEGATIVE" in resp.text


def test_unknown_test_is_404(client, loaded):
    assert client.get("/tests/0000-0").status_code == 404


def test_flowsheet_rows_link_to_detail(client, loaded):
    body = client.get("/").text
    assert 'href="/tests/13457-7"' in body
    assert 'href="/tests/GLUCOSE%2C%20URINE"' in body


def test_report_page(client, loaded):
    newest = loaded[-1]
    body = client.get(f"/reports/{newest}").text
    assert "Nov 12, 2026 report" in body
    assert "22 results, 6 outside range" in body
    assert f'href="/reports/{loaded[-2]}"' in body
    assert "Next report →" in body
    # Panels in printed order.
    assert body.index("LIPID PANEL, STANDARD") < body.index("COMPREHENSIVE METABOLIC PANEL")


def test_oldest_report_has_no_earlier(client, loaded):
    body = client.get(f"/reports/{loaded[0]}").text
    assert "← Earlier report" in body


def test_missing_report_is_404(client, loaded):
    assert client.get("/reports/999999").status_code == 404
