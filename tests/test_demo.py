import pytest
from fastapi.testclient import TestClient

from labtracker import db as store
from labtracker import demo
from labtracker.app import app, get_conn
from labtracker.parser import Report


@pytest.fixture
def demo_client(db, monkeypatch):
    monkeypatch.setenv("LABTRACKER_DEMO", "1")
    demo.load(db)
    db.commit()
    app.dependency_overrides[get_conn] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def test_loads_sample_reports(db):
    assert demo.load(db) == 6
    # Running it again replaces the sample data rather than doubling it.
    assert demo.load(db) == 6
    assert len(store.list_reports(db)) == 6


def test_refuses_a_database_with_other_reports(db):
    store.save_report(db, Report(collected=None, results=[]), "not-a-sample")
    with pytest.raises(demo.NotADemoDatabase):
        demo.load(db)
    assert len(store.list_reports(db)) == 1


def test_demo_line_on_every_screen(demo_client, db):
    report_id = store.list_reports(db)[0].id
    for path in ("/", "/reports", f"/reports/{report_id}", "/tests/2345-7"):
        body = demo_client.get(path).text
        assert "Every result here is made up" in body, path
        assert 'href="/import"' not in body, path


def test_import_does_not_exist_in_demo(demo_client, sample_report):
    assert demo_client.get("/import").status_code == 404
    resp = demo_client.post(
        "/import", files={"file": ("r.pdf", sample_report.read_bytes(), "application/pdf")}
    )
    assert resp.status_code == 404
    assert demo_client.post("/import/1/save").status_code == 404
    assert demo_client.post("/import/1/discard").status_code == 404


def test_sample_patient_label(demo_client):
    assert "Sample patient" in demo_client.get("/").text
