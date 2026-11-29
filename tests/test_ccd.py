"""C-CDA record exports (made-up fixtures from make_ccd_fixture.py)."""

from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from labtracker import db as store
from labtracker.ccd import NotCcd, read_ccd

FIXTURES = Path(__file__).parent / "fixtures"

SUMMARY = (FIXTURES / "ccd_summary.xml").read_bytes()
VISIT = (FIXTURES / "ccd_visit.xml").read_bytes()


@pytest.fixture
def reports():
    return read_ccd([SUMMARY, VISIT])


def rows(report):
    out = {}
    for r in report.results:
        assert r.test not in out, f"{r.test} read twice"
        out[r.test] = r
    return out


def test_one_report_per_collection_day_oldest_first(reports):
    assert [r.collected for r in reports] == [
        date(2024, 1, 10), date(2024, 3, 4), date(2024, 6, 20)
    ]
    assert {r.layout for r in reports} == {"ccd"}


def test_orders_repeated_across_documents_are_read_once(reports):
    assert list(rows(reports[0])) == [
        "CHOLESTEROL", "HDL", "CHOLESTEROL/HDL RATIO", "CHOLESTEROL, NON-HDL", "GLUCOSE, RANDOM"
    ]
    # The visit file alone still reads its order.
    (only,) = read_ccd([VISIT])
    assert len(only.results) == 4


def test_evening_draw_is_filed_under_its_local_day():
    # Collected 04:30 UTC on March 5, which is 8:30 PM on March 4 in California.
    assert read_ccd([SUMMARY])[1].collected == date(2024, 3, 4)
    assert read_ccd([SUMMARY], tz=ZoneInfo("UTC"))[1].collected == date(2024, 3, 5)


def test_values_units_and_ranges_as_the_lab_gave_them(reports):
    lipids = rows(reports[0])
    chol = lipids["CHOLESTEROL"]
    assert (chol.panel, chol.value, chol.value_num, chol.unit, chol.ref_range) == (
        "LIPID PANEL", "214", 214.0, "mg/dL", "<=199"
    )
    # A ratio with no unit stays without one.
    assert lipids["CHOLESTEROL/HDL RATIO"].unit is None
    # No range given: none is made up.
    assert lipids["CHOLESTEROL, NON-HDL"].ref_range is None


def test_unit_missing_from_the_value_comes_from_the_range(reports):
    chem = rows(reports[1])
    assert chem["SODIUM"].unit == "mEq/L"
    assert chem["SODIUM"].ref_range == "135 - 145 mEq/L"
    assert chem["GLOMERULAR FILTRATION RATE"].unit == "mL/min/BSA"


def test_censored_value_and_unit_only_range(reports):
    d2 = rows(reports[1])["VITAMIN D, 25-HYDROXY, D2"]
    assert (d2.value, d2.value_num, d2.value_cmp, d2.unit, d2.ref_range) == (
        "<4", 4.0, "<", "ng/mL", None
    )


def test_flags_lab_given_and_computed(reports):
    lipids, chem = rows(reports[0]), rows(reports[1])
    # Kaiser sends no flags: out of range is found from the range.
    assert lipids["CHOLESTEROL"].lab_flag is None
    assert lipids["CHOLESTEROL"].out_of_range
    assert not lipids["HDL"].out_of_range
    # A flag the lab did send is kept.
    assert chem["TSH"].lab_flag == "L"


def test_loinc_from_the_lab_else_unmapped(reports):
    chem = rows(reports[1])
    assert rows(reports[0])["HDL"].loinc == "2085-9"
    assert chem["MADE UP INDEX"].loinc is None
    # A code with a wrong check digit is not trusted.
    assert chem["BAD CODE TEST"].loinc is None


def test_rows_that_are_not_results(reports):
    chem = reports[1]
    names = [r.test for r in chem.results]
    assert "RACE" not in names  # eGFR's input
    assert not any(n.startswith("ACCESSION") for n in names)  # Epic's stub rows
    assert [(n.panel, n.test, n.text) for n in chem.not_reported] == [
        ("CHEM PANEL", "ALT", "No value in the record")
    ]


def test_text_results(reports):
    swabs = rows(reports[2])
    assert swabs["SARS-COV-2, QUALITATIVE, NAA"].value == "Not Detected"
    assert swabs["STREP A ANTIGEN"].ref_range == "Negative"


def test_patient_header_is_not_read(reports):
    every = " ".join(
        f"{r.panel} {r.test} {r.value} {r.unit} {r.ref_range}" for rep in reports for r in rep.results
    )
    assert "Testy" not in every and "MRN" not in every


def test_other_sections_are_ignored(reports):
    assert all(r.test != "" and r.unit != "/min" for rep in reports for r in rep.results)


@pytest.mark.parametrize(
    "data",
    [b"not xml", b"<html><body>hi</body></html>"],
)
def test_not_a_ccd(data):
    with pytest.raises(NotCcd):
        read_ccd([data])


def test_entity_expansion_is_refused():
    bomb = (
        b'<?xml version="1.0"?><!DOCTYPE d [<!ENTITY a "aaaa">]>'
        b'<ClinicalDocument xmlns="urn:hl7-org:v3">&a;</ClinicalDocument>'
    )
    with pytest.raises(Exception):  # noqa: B017  defusedxml's own error
        read_ccd([bomb])


def test_no_results_section_gives_no_reports():
    doc = b'<ClinicalDocument xmlns="urn:hl7-org:v3"><component/></ClinicalDocument>'
    assert read_ccd([doc]) == []


def test_saved_reports_get_the_same_flags_as_pdfs(db, reports):
    ids = [store.save_report(db, r, f"ccd-test-{i}", status="pending") for i, r in enumerate(reports)]
    flags = {r.test: r.computed_flag for i in ids for r in store.report_results(db, i)}
    assert flags["CHOLESTEROL"] == "H"
    assert flags["TSH"] == "L"
    assert flags["STREP A ANTIGEN"] == "A"
    assert flags["SARS-COV-2, QUALITATIVE, NAA"] is None


def test_each_report_lists_its_order_ids(reports):
    assert reports[0].source_ids == ["2.25.1001^5001", "2.25.1001^5002"]
    assert read_ccd([SUMMARY], skip={"2.25.1001^5001"})[0].source_ids == ["2.25.1001^5002"]
