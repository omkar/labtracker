from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def sample_report():
    return FIXTURES / "sample_report.pdf"


@pytest.fixture
def db():
    """A connection to a throwaway test database, emptied before and after each test.

    Set TEST_DATABASE_URL to run these. CI starts a Postgres service for
    them. Never point it at a database with real results in it.
    """
    import os

    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set")

    from labtracker import db as store

    conn = store.connect(url)
    store.init_db(conn)
    conn.execute("TRUNCATE reports, draw_notes CASCADE")
    conn.commit()
    try:
        yield conn
    finally:
        conn.rollback()
        conn.execute("TRUNCATE reports, draw_notes CASCADE")
        conn.commit()
        conn.close()


@pytest.fixture
def report_with_skipped_tables():
    return FIXTURES / "report_with_skipped_tables.pdf"


@pytest.fixture
def patient_edge_cases():
    return FIXTURES / "patient_edge_cases.pdf"


@pytest.fixture
def portal_printout():
    return FIXTURES / "portal_printout.pdf"


@pytest.fixture
def boston_heart_report():
    return FIXTURES / "boston_heart_report.pdf"
