from datetime import date

from labtracker.parser import parse_report


def by_test(report):
    return {r.test: r for r in report.results}


def test_reads_collection_date(sample_report):
    assert parse_report(sample_report).collected == date(2025, 3, 14)


def test_reads_every_result(sample_report):
    report = parse_report(sample_report)
    assert len(report.results) == 26  # and BUN/CREATININE RATIO, which has no result
    names = [r.test for r in report.results]
    assert names[0] == "CHOLESTEROL, TOTAL"
    assert names[-1] == "THYROID PEROXIDASE ANTIBODIES"


def test_result_fields(sample_report):
    glucose = by_test(parse_report(sample_report))["GLUCOSE"]
    assert glucose.panel == "COMPREHENSIVE METABOLIC PANEL"
    assert glucose.value == "92"
    assert glucose.value_num == 92.0
    assert glucose.unit == "mg/dL"
    assert glucose.ref_range == "65-99 mg/dL"
    assert glucose.out_of_range is False
    assert glucose.loinc == "2345-7"


def test_flags_out_of_range(sample_report):
    flagged = {r.test for r in parse_report(sample_report).results if r.out_of_range}
    assert flagged == {
        "CHOLESTEROL, TOTAL",
        "HDL CHOLESTEROL",
        "LDL-CHOLESTEROL",
        "CHOL/HDLC RATIO",
        "POTASSIUM",
        "ALT",
        "HEMOGLOBIN",
        "RDW",
        "HEMOGLOBIN A1c",
    }


def test_comment_lines_are_not_results(sample_report):
    names = {r.test for r in parse_report(sample_report).results}
    assert not any(n.startswith(("Fasting", "Desirable", "Not Reported", "For the")) for n in names)


def test_panel_carries_over_page_break(sample_report):
    results = by_test(parse_report(sample_report))
    assert results["RDW"].panel == "CBC (H/H, RBC, INDICES, WBC, PLT)"
    assert results["PLATELET COUNT"].panel == "CBC (H/H, RBC, INDICES, WBC, PLT)"
    assert results["TSH"].panel == "TSH"


def test_non_numeric_values(sample_report):
    results = by_test(parse_report(sample_report))
    tpo = results["THYROID PEROXIDASE ANTIBODIES"]
    assert tpo.value == "<1"
    assert (tpo.value_cmp, tpo.value_num) == ("<", 1.0)
    assert tpo.out_of_range is False  # "<1" is all inside "<9"


def test_notes_are_not_values(sample_report):
    report = parse_report(sample_report)
    assert "BUN/CREATININE RATIO" not in by_test(report)
    assert [(n.test, n.text, n.panel) for n in report.not_reported] == [
        ("BUN/CREATININE RATIO", "SEE NOTE:", "COMPREHENSIVE METABOLIC PANEL"),
    ]


def test_trusts_lab_color_when_range_check_agrees(sample_report):
    # HDL is shown in red by the lab and is also below "> OR = 40".
    hdl = by_test(parse_report(sample_report))["HDL CHOLESTEROL"]
    assert hdl.lab_flag == "out"
    assert hdl.out_of_range


def test_records_pages(sample_report):
    report = parse_report(sample_report)
    assert report.pages == 2
    results = by_test(report)
    assert results["GLUCOSE"].page == 1
    assert results["TSH"].page == 2


def test_reads_from_open_file(sample_report):
    with open(sample_report, "rb") as f:
        assert len(parse_report(f).results) == 26


def test_clean_report_has_no_skipped_tables(sample_report):
    assert parse_report(sample_report).skipped == []


def test_reports_tables_it_cannot_read(report_with_skipped_tables):
    report = parse_report(report_with_skipped_tables)
    assert [(t.heading, t.header) for t in report.skipped] == [
        ("URINALYSIS, MICROSCOPIC", "Analyte Result Units Reference Range"),
        ("CULTURE, URINE", "Analyte Value"),  # header read, but no result rows under it
    ]
    assert all(t.page == 2 for t in report.skipped)


def test_skipped_tables_do_not_disturb_the_rest(report_with_skipped_tables, sample_report):
    with_skipped = parse_report(report_with_skipped_tables)
    clean = parse_report(sample_report)
    assert [(r.panel, r.test, r.value) for r in with_skipped.results] == [
        (r.panel, r.test, r.value) for r in clean.results
    ]
    # Rows from the unread table are not picked up under another panel.
    assert "WBC" not in {r.test for r in with_skipped.results}
