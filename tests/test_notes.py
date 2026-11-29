"""A note on a draw: one short line about the day the blood was taken.

The note belongs to the collection date, not to one report, so two reports
collected the same day share it.

The notes are the owner's own, from their bloodwork spreadsheet, as the
owner chose, on shifted dates. Where a test needs a
character to escape ("<", a quote mark), it is added to one of them.
"""

import re
from datetime import date

import pytest
from fastapi.testclient import TestClient

from labtracker import charts, flowsheet, sample_data
from labtracker import db as store
from labtracker.app import app, get_conn
from labtracker.parser import Report

NOTES = {
    date(2010, 11, 18): "After taking fish oil daily",
    date(2012, 11, 6): "After 3 months of being vegan (no omega 3 supplements)",
    date(2020, 10, 23): "After 3 months of keto",
    date(2025, 5, 20): "Eating better, drinking less, walking",
    date(2025, 6, 19): "5 weeks Zepbound Fish Oil",
    date(2025, 7, 23): "4 weeks on Repatha",
}
DAY = date(2025, 7, 23)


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


def report(db, collected, sha):
    return store.save_report(db, Report(collected=collected, results=[]), sha)


# Storage


def test_a_report_has_no_note_until_one_is_set(db):
    rid = report(db, DAY, "n1")
    assert store.get_report(db, rid).note is None
    assert store.notes(db) == {}


def test_note_is_kept_by_collection_date(db):
    first, second = report(db, DAY, "n1"), report(db, DAY, "n2")
    other = report(db, date(2025, 6, 19), "n3")
    store.set_note(db, DAY, "4 weeks on Repatha")
    assert store.get_report(db, first).note == "4 weeks on Repatha"
    assert store.get_report(db, second).note == "4 weeks on Repatha"
    assert store.get_report(db, other).note is None
    assert store.notes(db) == {DAY: "4 weeks on Repatha"}
    assert [r.note for r in store.list_reports(db)] == ["4 weeks on Repatha"] * 2 + [None]


def test_setting_a_note_again_replaces_it(db):
    store.set_note(db, DAY, "4 weeks on Repatha")
    store.set_note(db, DAY, "5 weeks on Repatha")
    assert store.notes(db) == {DAY: "5 weeks on Repatha"}


def test_note_is_one_line(db):
    store.set_note(db, DAY, "  5 weeks\nZepbound \n\n Fish Oil ")
    assert store.notes(db) == {DAY: NOTES[date(2025, 6, 19)]}


@pytest.mark.parametrize("text", ["", "   ", "\n"])
def test_an_empty_note_removes_it(db, text):
    store.set_note(db, DAY, "4 weeks on Repatha")
    store.set_note(db, DAY, text)
    assert store.notes(db) == {}


def test_a_note_too_long_is_refused(db):
    with pytest.raises(ValueError):
        store.set_note(db, DAY, "x" * (store.NOTE_MAX + 1))
    store.set_note(db, DAY, "x" * store.NOTE_MAX)
    assert len(store.notes(db)[DAY]) == store.NOTE_MAX


def test_note_outlives_its_report(db):
    """Deleting a report to import it again keeps what was written about the day."""
    rid = report(db, DAY, "n1")
    store.set_note(db, DAY, "After 3 months of keto")
    store.delete_report(db, rid)
    assert store.get_report(db, report(db, DAY, "n2")).note == "After 3 months of keto"


def test_results_grid_columns_carry_the_note(db, saved):
    store.set_note(db, date(2026, 11, 12), "Eating better, drinking less, walking")
    fs = flowsheet.build(db)
    assert [c.note for c in fs.columns] == [None] * 5 + ["Eating better, drinking less, walking"]


# JSON API


def test_api_sets_reads_and_removes_a_note(client, saved):
    newest = saved[-1]
    resp = client.put(f"/api/v1/reports/{newest}/note", json={"note": " After taking fish oil daily "})
    assert resp.status_code == 200
    assert resp.json()["id"] == newest
    assert resp.json()["note"] == "After taking fish oil daily"
    assert client.get(f"/api/v1/reports/{newest}").json()["note"] == "After taking fish oil daily"
    assert [r["note"] for r in client.get("/api/v1/reports").json()] == ["After taking fish oil daily"] + [None] * 5

    assert client.delete(f"/api/v1/reports/{newest}/note").status_code == 204
    assert client.get(f"/api/v1/reports/{newest}").json()["note"] is None
    assert client.delete(f"/api/v1/reports/{newest}/note").status_code == 204  # none left: still gone


def test_api_refuses_an_empty_or_long_note(client, saved):
    url = f"/api/v1/reports/{saved[-1]}/note"
    assert client.put(url, json={"note": "   "}).status_code == 422
    assert client.put(url, json={"note": "x" * (store.NOTE_MAX + 1)}).status_code == 422
    assert client.put(url, json={}).status_code == 422
    assert client.get(f"/api/v1/reports/{saved[-1]}").json()["note"] is None


def test_api_note_needs_a_saved_report(client, db, saved):
    resp = client.put("/api/v1/reports/999999/note", json={"note": "x"})
    assert resp.status_code == 404
    assert resp.json() == {"detail": "No saved report with that id."}
    assert client.delete("/api/v1/reports/999999/note").status_code == 404


def test_api_note_needs_a_collection_date(client, db):
    rid = report(db, None, "n-undated")
    resp = client.put(f"/api/v1/reports/{rid}/note", json={"note": "x"})
    assert resp.status_code == 409
    assert resp.json() == {"detail": "This report has no collection date, so it can't hold a note."}
    assert client.delete(f"/api/v1/reports/{rid}/note").status_code == 409


def test_api_notes_cannot_be_changed_in_the_demo(client, saved, monkeypatch):
    monkeypatch.setenv("LABTRACKER_DEMO", "1")
    assert client.put(f"/api/v1/reports/{saved[-1]}/note", json={"note": "x"}).status_code == 404
    assert client.delete(f"/api/v1/reports/{saved[-1]}/note").status_code == 404


# Pages


def test_report_page_offers_to_add_a_note(client, saved):
    body = client.get(f"/reports/{saved[-1]}").text
    assert f'action="/reports/{saved[-1]}/note"' in body
    assert "Add a note" in body
    assert 'class="draw-note"' not in body


def test_report_page_saves_and_shows_the_note(client, saved):
    newest = saved[-1]
    resp = client.post(f"/reports/{newest}/note", data={"note": "Eating better, drinking <less>, walking"}, follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == f"/reports/{newest}"
    body = client.get(f"/reports/{newest}").text
    assert '<p class="draw-note">Eating better, drinking &lt;less&gt;, walking</p>' in body
    assert "Change the note" in body
    assert 'value="Eating better, drinking &lt;less&gt;, walking"' in body  # the form starts from what is there


def test_report_page_removes_the_note_when_saved_empty(client, db, saved):
    newest = saved[-1]
    client.post(f"/reports/{newest}/note", data={"note": "Eating better, drinking less, walking"})
    resp = client.post(f"/reports/{newest}/note", data={"note": ""}, follow_redirects=False)
    assert resp.status_code == 303
    assert store.notes(db) == {}


def test_report_page_keeps_a_long_note_out(client, db, saved):
    newest = saved[-1]
    resp = client.post(f"/reports/{newest}/note", data={"note": "x" * (store.NOTE_MAX + 1)})
    assert resp.status_code == 400
    assert f"A note can be up to {store.NOTE_MAX} characters" in resp.text
    assert store.notes(db) == {}


def test_note_form_for_a_missing_report_is_404(client, saved):
    assert client.post("/reports/999999/note", data={"note": "x"}).status_code == 404


def test_report_with_no_date_has_no_note_form(client, db):
    rid = report(db, None, "n-undated")
    db.commit()
    assert "/note" not in client.get(f"/reports/{rid}").text
    assert client.post(f"/reports/{rid}/note", data={"note": "x"}).status_code == 404


def test_demo_shows_notes_but_has_no_form(client, db, saved, monkeypatch):
    store.set_note(db, date(2026, 11, 12), "Eating better, drinking less, walking")
    monkeypatch.setenv("LABTRACKER_DEMO", "1")
    body = client.get(f"/reports/{saved[-1]}").text
    assert '<p class="draw-note">Eating better, drinking less, walking</p>' in body
    assert "/note" not in body
    assert client.post(f"/reports/{saved[-1]}/note", data={"note": "x"}).status_code == 404


def test_reports_list_shows_each_note(client, db, saved):
    store.set_note(db, date(2026, 11, 12), "Eating better, drinking less, walking")
    body = client.get("/reports").text
    assert body.count('class="aside note"') == 1
    assert "Eating better, drinking less, walking" in body


def test_results_grid_marks_a_draw_with_a_note(client, db, saved):
    assert 'class="note"' not in client.get("/").text
    store.set_note(db, date(2026, 11, 12), '4 weeks on "Repatha"')
    body = client.get("/").text
    # The note is the marker's title, and the marker opens the report, where the note is shown.
    marker = f'<a class="note" href="/reports/{saved[-1]}" title="4 weeks on &#34;Repatha&#34;">note</a>'
    assert body.count(marker) == 1


# Trend charts: a mark at each draw with a note, numbered, and listed under the chart


def chart_row(dates, notes):
    """A test read on every date, and the grid's columns with the notes given by date."""
    columns = [flowsheet.Column(report_id=i, collected_on=d, note=notes.get(d)) for i, d in enumerate(dates)]
    cell = flowsheet.Cell(value="1.0", value_num=1.0, unit="mg/L", ref_range="0.0-4.9", flag=None)
    return flowsheet.TestRow(key="X", name="X", loinc=None, panel=None, cells=[cell] * len(dates)), columns


def tags(svg):
    return re.findall(r'<text class="note-tag"[^>]*>([^<]+)</text>', svg)


YEARS = [date(2010, 11, 18), date(2012, 11, 6), date(2020, 10, 23), date(2023, 3, 2), date(2026, 2, 1)]


def test_chart_without_notes_has_no_marks():
    row, columns = chart_row(YEARS, {})
    assert charts.noted(columns) == []
    svg = charts.detail_chart(row, columns)
    assert "note-mark" not in svg and tags(svg) == []


@pytest.mark.parametrize("narrow", [False, True])
def test_chart_marks_each_noted_draw(narrow):
    row, columns = chart_row(YEARS, {YEARS[1]: "After 3 months of being <vegan>", YEARS[2]: "After 3 months of keto"})
    assert [(n, c.collected_on) for n, c in charts.noted(columns)] == [(1, YEARS[1]), (2, YEARS[2])]
    svg = charts.detail_chart(row, columns, narrow)
    assert svg.count('class="note-mark"') == 2
    assert tags(svg) == ["1", "2"]
    assert "<title>1. Nov 6, 2012: After 3 months of being &lt;vegan&gt;</title>" in svg
    assert "<title>2. Oct 23, 2020: After 3 months of keto</title>" in svg


def test_chart_mark_sits_at_its_draw():
    row, columns = chart_row(YEARS, {YEARS[0]: NOTES[YEARS[0]], YEARS[-1]: "4 weeks on Repatha"})
    svg = charts.detail_chart(row, columns)
    marks = [float(x) for x in re.findall(r'<line class="note-mark" x1="([\d.]+)"', svg)]
    points = [float(x) for x in re.findall(r'<circle cx="([\d.]+)"', svg)]
    assert marks == [points[0], points[-1]]


@pytest.mark.parametrize("narrow", [False, True])
def test_marks_too_close_to_tell_apart_share_a_tag(narrow):
    # Three draws in two months, on a chart of twenty years: their numbers would sit on each other.
    dates = [date(2005, 9, 13), date(2012, 11, 6), date(2025, 5, 20), date(2025, 6, 19), date(2025, 7, 23)]
    row, columns = chart_row(dates, {d: NOTES[d] for d in dates[1:]})
    svg = charts.detail_chart(row, columns, narrow)
    assert svg.count('class="note-mark"') == 4  # every draw keeps its own line
    assert tags(svg) == ["1", "2–4"]


def test_tags_stay_inside_the_chart():
    row, columns = chart_row(YEARS, {YEARS[0]: NOTES[YEARS[0]], YEARS[-1]: "4 weeks on Repatha"})
    for narrow, width in ((False, 1180), (True, 360)):
        svg = charts.detail_chart(row, columns, narrow)
        for x, anchor in re.findall(r'<text class="note-tag" x="([\d.]+)" y="[\d.]+" text-anchor="(\w+)"', svg):
            assert anchor == "middle" and 6 <= float(x) <= width - 6


def test_reports_collected_the_same_day_are_marked_once():
    day = date(2020, 10, 23)
    row, columns = chart_row([date(2010, 11, 18), day, day, date(2026, 2, 1)], {day: "After 3 months of keto"})
    assert [(n, c.report_id) for n, c in charts.noted(columns)] == [(1, 1)]
    assert charts.detail_chart(row, columns).count('class="note-mark"') == 1


def test_detail_page_lists_the_notes_under_the_chart(client, db, saved):
    assert "chart-notes" not in client.get("/tests/13457-7").text
    store.set_note(db, date(2025, 3, 11), "After 3 months of being <vegan>")
    store.set_note(db, date(2026, 11, 12), "4 weeks on Repatha")
    body = client.get("/tests/13457-7").text
    listed = re.findall(r'<li><span class="k">(\d)</span><a href="/reports/(\d+)">([^<]+)</a>([^<]+)</li>', body)
    assert listed == [
        ("1", str(saved[2]), "Mar 11, 2025", " After 3 months of being &lt;vegan&gt;"),
        ("2", str(saved[5]), "Nov 12, 2026", " 4 weeks on Repatha"),
    ]
    assert body.count('class="note-mark"') == 4  # two marks, on the wide chart and the narrow one


def test_a_test_with_no_chart_lists_no_notes(client, db, saved):
    store.set_note(db, date(2026, 11, 12), "4 weeks on Repatha")
    fs = flowsheet.build(db)
    urine = next(r for r in fs.rows if r.name == "GLUCOSE, URINE")
    assert "chart-notes" not in client.get(f"/tests/{urine.key}").text


def test_api_lists_notes_oldest_first(client, db, saved):
    assert client.get("/api/v1/notes").json() == []
    store.set_note(db, date(2026, 11, 12), "4 weeks on Repatha")
    store.set_note(db, date(2025, 3, 11), "After 3 months of being vegan (no omega 3 supplements)")
    assert client.get("/api/v1/notes").json() == [
        {"collected_on": "2025-03-11", "note": "After 3 months of being vegan (no omega 3 supplements)"},
        {"collected_on": "2026-11-12", "note": "4 weeks on Repatha"},
    ]
