"""Units: spellings of one unit, and the few exact conversions the app makes."""

from datetime import date

import pytest
from fastapi.testclient import TestClient

from labtracker import db as store
from labtracker import flowsheet, units
from labtracker.app import app, get_conn
from labtracker.db import StoredResult
from labtracker.parser import Report, Result
from labtracker.review import row_issues

CRP, HS_CRP, LPA_NMOL, LPA_MASS = "1988-5", "30522-7", "43583-4", "10835-7"
NEUTROPHILS, LYMPHOCYTES, MONOCYTES, EOSINOPHILS, BASOPHILS = (
    "751-8", "731-0", "742-7", "711-2", "704-7",
)
ALT, AST, ALP, TSH, WBC, RBC = "1742-6", "1920-8", "6768-6", "3016-3", "6690-2", "789-8"
INSULIN = "20448-7"


# --- One test per conversion, with the readings that need it -----------------


@pytest.mark.parametrize("loinc, printed, unit, shown, row_unit", [
    # Older Quest reports print CRP in mg/dL; later ones use mg/L.
    (CRP, "0.21", "mg/dL", "2.1", "mg/L"),
    # LabCorp prints absolute counts in x10E3/uL; Quest uses cells/uL.
    (NEUTROPHILS, "2.5", "x10E3/uL", "2500", "cells/uL"),
    (LYMPHOCYTES, "2.0", "x10E3/uL", "2000", "cells/uL"),
    (MONOCYTES, "0.5", "x10E3/uL", "500", "cells/uL"),
    (EOSINOPHILS, "0.2", "x10E3/uL", "200", "cells/uL"),
    (BASOPHILS, "0.0", "x10E3/uL", "0", "cells/uL"),
])
def test_each_conversion_is_an_exact_power_of_ten(loinc, printed, unit, shown, row_unit):
    shift = units.shift(unit, row_unit, loinc)
    assert shift is not None and shift > 0
    assert units.shifted(printed, shift) == shown
    # And back.
    assert units.shift(row_unit, unit, loinc) == -shift
    assert float(units.shifted(shown, -shift)) == float(printed)


def test_every_conversion_in_the_table_has_its_test():
    tested = {CRP, NEUTROPHILS, LYMPHOCYTES, MONOCYTES, EOSINOPHILS, BASOPHILS}
    assert {loinc for loinc, *_ in units.CONVERSIONS} == tested


def test_absolute_counts_convert_from_either_spelling():
    assert units.shift("Thousand/uL", "cells/uL", NEUTROPHILS) == 3
    assert units.shift("THOUS/MCL", "CELLS/MCL", NEUTROPHILS) == 3


@pytest.mark.parametrize("a, b, loinc", [
    ("mg/dL", "mg/L", HS_CRP),  # hs-CRP is its own test; the table has no entry for it
    ("nmol/L", "mg/dL", LPA_NMOL),  # Lp(a): the factor depends on the molecule
    ("nmol/L", "mg/dL", LPA_MASS),
    ("mg/dL", "mg/L", None),  # no code, no conversion
    ("mg/dL", "mmol/L", "2345-7"),  # glucose: a molar mass, not a power of ten
])
def test_nothing_converts_across_methods_or_by_a_molecules_mass(a, b, loinc):
    assert units.shift(a, b, loinc) is None


@pytest.mark.parametrize("a, b, loinc", [
    ("x10E3/uL", "Thousand/uL", WBC),
    ("x10E6/uL", "Million/uL", RBC),
    ("uIU/mL", "mIU/L", TSH),
    ("IU/L", "U/L", ALT),
    ("IU/L", "U/L", AST),
    ("IU/L", "U/L", ALP),
    # Quest prints insulin in uIU/mL; Berkeley HeartLab in µU/ml.
    ("uIU/mL", "µU/ml", INSULIN),
    ("uIU/mL", "µIU/mL", INSULIN),
    ("uIU/mL", "uU/mL", INSULIN),
    ("µIU/mL", "uIU/mL", TSH),  # µ and u are both micro
    ("mg/dL", "mg/dl", None),  # case, as OCR sometimes reads it
    # Quest's older printouts, with MCL for microliter.
    ("Thousand/uL", "THOUS/MCL", WBC),
    ("Million/uL", "MILL/MCL", RBC),
    ("cells/uL", "CELLS/MCL", NEUTROPHILS),
])
def test_spellings_of_one_unit_are_the_same_unit(a, b, loinc):
    assert units.shift(a, b, loinc) == 0
    assert units.shift(b, a, loinc) == 0


def test_a_unit_and_an_international_unit_are_one_only_where_the_table_says():
    assert units.shift("IU/L", "U/L", "2345-7") is None
    assert units.shift("µU/mL", "uIU/mL", TSH) is None


def test_iu_and_u_are_one_unit_only_for_the_enzymes():
    assert units.shift("IU/L", "U/L", "2243-4") is None  # a hormone in IU/L is not U/L


@pytest.mark.parametrize("text, shift, unit, shown", [
    ("<0.80 mg/dL", 1, ("mg/dL", "mg/L"), "<8.0 mg/L"),
    ("1.8-7.8 x10E3/uL", 3, ("x10E3/uL", "cells/uL"), "1800-7800 cells/uL"),
    ("1500-7800", -3, ("cells/uL", "x10E3/uL"), "1.500-7.800"),
    ("<0.5 mg/dl (calc)", 1, ("mg/dL", "mg/L"), "<5 mg/L (calc)"),
    ("> OR = 40", 1, None, "> OR = 400"),
])
def test_a_range_is_shifted_number_by_number(text, shift, unit, shown):
    assert units.shifted(text, shift, unit) == shown


# --- Review: a spelling or an exact conversion is not a unit change ----------


def stored(unit, loinc):
    return StoredResult(
        id=1, report_id=1, position=0, page=1, panel="P", test="T", loinc=loinc, value="1",
        value_num=None, unit=unit, ref_range=None, lab_flag=None, computed_flag=None,
        source="parser", confirmed=True,
    )


@pytest.mark.parametrize("unit, previous, loinc, changed", [
    ("x10E3/uL", "Thousand/uL", WBC, False),
    ("IU/L", "U/L", ALT, False),
    ("mg/dL", "mg/L", CRP, False),  # converted on the trend
    ("mmol/L", "mg/dL", "2345-7", True),
    ("mg/dL", "mg/L", HS_CRP, True),
])
def test_review_flags_only_units_that_cannot_share_a_row(unit, previous, loinc, changed):
    issues = [i.label for i in row_issues(stored(unit=unit, loinc=loinc), previous)]
    assert (f"Unit changed from {previous}" in issues) is changed


# --- On the screens ----------------------------------------------------------


def crp_reports():
    def crp(value, unit, ref_range, flag=None):
        return Result(
            panel="CRP", test="C-REACTIVE PROTEIN", value=value, value_num=float(value), unit=unit,
            ref_range=ref_range, lab_flag=flag, out_of_range=False, loinc=CRP, page=1,
        )

    return [
        Report(collected=date(2011, 3, 15), results=[crp("0.21", "mg/dL", "<0.80 mg/dL")]),
        Report(collected=date(2013, 6, 2), results=[crp("0.5", "mg/L", "0.0-4.9 mg/L")]),
    ]


@pytest.fixture
def crp(db):
    ids = [store.save_report(db, r, str(i) * 64) for i, r in enumerate(crp_reports())]
    db.commit()
    return ids


@pytest.fixture
def client(db):
    app.dependency_overrides[get_conn] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def test_a_reading_in_another_unit_joins_the_row_converted(db, crp):
    [row] = flowsheet.build(db).rows
    old, new = row.cells
    assert row.unit == "mg/L"
    assert (old.value, old.value_num, old.unit, old.ref_range) == ("2.1", 2.1, "mg/L", "<8.0 mg/L")
    assert (old.printed.value, old.printed.unit, old.printed.ref_range) == ("0.21", "mg/dL", "<0.80 mg/dL")
    assert old.flag is None  # decided on the printed value and range, and kept
    assert new.printed is None and new.value == "0.5"
    # The trend reads as the drop it was, not a doubling.
    assert flowsheet.change(row, 1) == "−1.6"


def test_the_flag_stays_the_one_decided_on_the_printed_value(db):
    [old, new] = crp_reports()
    old.results[0].lab_flag = "H"
    for i, r in enumerate([old, new]):
        store.save_report(db, r, str(i) * 64)
    [row] = flowsheet.build(db).rows
    assert row.cells[0].flag == "H"


def test_a_converted_value_is_marked_and_shows_what_was_printed(client, crp):
    grid = client.get("/").text
    assert '<span class="cv">2.1</span>' in grid
    assert "printed as 0.21 mg/dL, range &lt;0.80 mg/dL" in grid  # the cell's tooltip
    history = client.get(f"/tests/{CRP}").text
    assert '<span class="cv">2.1</span>' in history
    printed = "printed as 0.21 mg/dL, range &lt;0.80 mg/dL"
    assert f'<span class="pn">{printed}</span>' in history and f"<span>{printed}</span>" in history
    assert "readings printed in mg/dL are shown in mg/L" in history
    assert history.count(printed) == 4  # the table, the phone list and both charts' tooltips
    # The report is checked against the paper, so it shows what was printed.
    report = client.get(f"/reports/{crp[0]}").text
    assert ">0.21<" in report and "2.1" not in report and "&lt;0.80 mg/dL" in report


def test_spellings_join_with_no_mark(db, client):
    def wbc(value, unit):
        return Result(
            panel="CBC", test="WBC", value=value, value_num=float(value), unit=unit,
            ref_range="3.8-10.8", lab_flag=None, out_of_range=False, loinc=WBC, page=1,
        )

    store.save_report(db, Report(collected=date(2012, 1, 1), results=[wbc("5.2", "x10E3/uL")]), "a" * 64)
    store.save_report(db, Report(collected=date(2013, 1, 1), results=[wbc("6.1", "Thousand/uL")]), "b" * 64)
    db.commit()
    [row] = flowsheet.build(db).rows
    assert [c.printed for c in row.cells] == [None, None]
    assert 'class="cv"' not in client.get("/").text
