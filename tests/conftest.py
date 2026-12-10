import os
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"

# Tesseract spreads each page over every core, which is slower on pages this
# small and much slower when the tests already run on every core (pytest -n).
os.environ.setdefault("OMP_THREAD_LIMIT", "1")


@pytest.fixture
def sample_report():
    return FIXTURES / "sample_report.pdf"


@pytest.fixture(scope="session")
def test_database_url():
    """Where the throwaway test database is, or None if none was given.

    Set TEST_DATABASE_URL to run the tests that need it. CI starts a Postgres
    service for them. Never point it at a database with real results in it.

    When the tests run on several cores (pytest -n), each worker gets a
    database of its own on the same server, named after the one given, so
    the workers do not empty each other's tables.
    """
    url = os.environ.get("TEST_DATABASE_URL")
    worker = os.environ.get("PYTEST_XDIST_WORKER")
    if not url or not worker:
        return url

    import psycopg
    from psycopg import sql
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    name = f"{conninfo_to_dict(url)['dbname']}_{worker}"
    with psycopg.connect(url, autocommit=True) as conn:
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    return make_conninfo(url, dbname=name)


@pytest.fixture
def db(test_database_url):
    """A connection to the throwaway test database, emptied before and after each test."""
    if not test_database_url:
        pytest.skip("TEST_DATABASE_URL not set")

    from labtracker import db as store

    conn = store.connect(test_database_url)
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
