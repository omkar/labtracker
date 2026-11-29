from datetime import date

import pytest

from labtracker import db as store
from labtracker.parser import Report, Result, parse_report, read_value


def result(test, value, ref_range=None, lab_flag=None, unit=None, panel="PANEL"):
    try:
        num = float(value)
    except ValueError:
        num = None
    return Result(
        panel=panel,
        test=test,
        value=value,
        value_num=num,
        unit=unit,
        ref_range=ref_range,
        lab_flag=lab_flag,
        out_of_range=False,
        loinc=None,
    )


@pytest.mark.parametrize(
    "value, ref_range, expected",
    [
        ("92", "65-99 mg/dL", None),
        ("104", "65-99 mg/dL", "H"),
        ("60", "65-99 mg/dL", "L"),
        ("65", "65-99 mg/dL", None),
        ("39", "> OR = 40 mg/dL", "L"),
        ("40", "> OR = 40 mg/dL", None),
        ("200", "<200 mg/dL", "H"),
        ("199", "<200 mg/dL", None),
        ("NEGATIVE", "NEGATIVE", None),
        ("POSITIVE", "NEGATIVE", "A"),
        ("SEE NOTE:", None, None),
        ("<1", "<9 IU/mL", None),
        ("<10", "10-50", "L"),  # all of "<10" is below the range
        ("<20", "10-50", None),  # may be in range: not flagged
        (">90", "<90", "H"),
    ],
)
def test_computed_flag(value, ref_range, expected):
    num, cmp = read_value(value)
    assert store.computed_flag(value, num, ref_range, cmp) == expected


# Everything below needs a test database.


def test_save_and_read_back(db, sample_report):
    report = parse_report(sample_report)
    report_id = store.save_report(db, report, store.file_hash(sample_report.read_bytes()))

    saved = store.get_report(db, report_id)
    assert saved.collected_on == date(2025, 3, 14)
    assert saved.page_count == 2
    assert saved.result_count == 26
    assert saved.flagged_count == 9

    rows = store.report_results(db, report_id)
    assert [r.test for r in rows] == [r.test for r in report.results]
    glucose = next(r for r in rows if r.test == "GLUCOSE")
    assert glucose.value == "92"
    assert float(glucose.value_num) == 92.0
    assert glucose.loinc == "2345-7"
    assert glucose.ref_range == "65-99 mg/dL"
    assert glucose.page == 1
    assert glucose.source == "parser"
    assert glucose.confirmed


def test_lab_flag_and_computed_flag_are_kept_apart(db):
    report = Report(
        collected=date(2026, 1, 5),
        results=[
            result("A", "250", "<200 mg/dL", lab_flag="H"),  # both agree
            result("B", "152", "<150 mg/dL"),  # outside range, no lab flag
            result("C", "5.0", "3.5-5.3", lab_flag="out"),  # lab says out, range says fine
        ],
    )
    rid = store.save_report(db, report, "hash-flags")
    rows = {r.test: r for r in store.report_results(db, rid)}
    assert (rows["A"].lab_flag, rows["A"].computed_flag) == ("H", "H")
    assert (rows["B"].lab_flag, rows["B"].computed_flag) == (None, "H")
    assert (rows["C"].lab_flag, rows["C"].computed_flag) == ("out", None)
    assert all(r.flagged for r in rows.values())


def test_same_pdf_twice_is_refused(db):
    report = Report(collected=date(2026, 1, 5), results=[result("A", "1", "0-2")])
    first = store.save_report(db, report, "same-hash")
    with pytest.raises(store.DuplicateReport) as err:
        store.save_report(db, report, "same-hash")
    assert err.value.report_id == first
    assert err.value.status == "saved"


def test_pending_imports_are_not_listed_until_saved(db):
    report = Report(collected=date(2026, 1, 5), results=[result("A", "1", "0-2")])
    rid = store.save_report(db, report, "h-pending", status="pending")
    assert store.list_reports(db) == []
    assert store.get_report(db, rid).status == "pending"
    assert store.mark_saved(db, rid)
    assert [r.id for r in store.list_reports(db)] == [rid]
    assert not store.mark_saved(db, rid)  # already saved


def test_stale_pending_imports_are_dropped(db):
    report = Report(collected=date(2026, 1, 5), results=[])
    old = store.save_report(db, report, "h-old", status="pending")
    kept = store.save_report(db, report, "h-new", status="pending")
    db.execute("UPDATE reports SET imported_at = now() - interval '2 days' WHERE id = %s", (old,))
    assert store.drop_stale_imports(db) == 1
    assert store.get_report(db, old) is None
    assert store.get_report(db, kept) is not None


def test_previous_units(db):
    def rep(d, unit, h, status="saved"):
        r = result("GLUCOSE", "90", "65-99", unit=unit)
        r.loinc = "2345-7"
        return store.save_report(db, Report(collected=d, results=[r]), h, status=status)

    rep(date(2024, 1, 1), "mg/dL", "u1")
    rep(date(2025, 1, 1), "mmol/L", "u2")
    rep(date(2025, 6, 1), "g/L", "u3", status="pending")  # not saved, ignored
    assert store.previous_units(db, date(2025, 12, 1)) == {"2345-7": "mmol/L"}
    assert store.previous_units(db, date(2024, 6, 1)) == {"2345-7": "mg/dL"}
    assert store.previous_units(db, date(2023, 1, 1)) == {}


def test_reports_listed_newest_first(db):
    for d, h in [(date(2024, 3, 1), "h1"), (date(2026, 2, 1), "h2"), (date(2025, 6, 1), "h3")]:
        store.save_report(db, Report(collected=d, results=[]), h)
    assert [r.collected_on.year for r in store.list_reports(db)] == [2026, 2025, 2024]


def test_unconfirmed_rows_do_not_count_as_flagged(db):
    rid = store.save_report(
        db, Report(collected=date(2026, 1, 5), results=[result("A", "9", "0-2")]), "h-unc"
    )
    db.execute("UPDATE results SET source = 'claude', confirmed = false WHERE report_id = %s", (rid,))
    assert store.get_report(db, rid).flagged_count == 0


def test_delete_removes_results(db):
    rid = store.save_report(
        db, Report(collected=date(2026, 1, 5), results=[result("A", "1", "0-2")]), "h-del"
    )
    assert store.delete_report(db, rid)
    assert store.get_report(db, rid) is None
    assert store.report_results(db, rid) == []
    assert not store.delete_report(db, rid)


def test_missing_report(db):
    assert store.get_report(db, 999999) is None


def test_skipped_tables_are_stored(db, report_with_skipped_tables):
    report = parse_report(report_with_skipped_tables)
    rid = store.save_report(db, report, "h-skipped")
    assert [t.heading for t in store.skipped_tables(db, rid)] == [
        "URINALYSIS, MICROSCOPIC",
        "CULTURE, URINE",
    ]
    store.delete_report(db, rid)
    assert store.skipped_tables(db, rid) == []


def test_censored_values_and_notes_are_stored(db, sample_report):
    report = parse_report(sample_report)
    rid = store.save_report(db, report, "h-censored")
    tpo = next(r for r in store.report_results(db, rid) if r.test == "THYROID PEROXIDASE ANTIBODIES")
    assert (tpo.value, tpo.value_cmp, float(tpo.value_num)) == ("<1", "<", 1.0)
    assert tpo.computed_flag is None
    assert [(n.test, n.text) for n in store.not_reported(db, rid)] == [
        ("BUN/CREATININE RATIO", "SEE NOTE:"),
    ]


def test_zones_are_stored(db, boston_heart_report):
    rid = store.save_report(db, parse_report(boston_heart_report), "h-zones")
    tc = next(r for r in store.report_results(db, rid) if r.test == "Total Cholesterol")
    assert tc.zone == "Borderline"
    assert [z["label"] for z in tc.ref_zones] == ["Optimal", "Borderline", "Increased"]
    layout = db.execute("SELECT layout FROM reports WHERE id = %s", (rid,)).fetchone()["layout"]
    assert layout == "boston-heart"

