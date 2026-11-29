from labtracker.db import StoredResult
from labtracker.review import flag_letter, flag_word, review_rows, row_issues


def stored(test="GLUCOSE", loinc="2345-7", unit="mg/dL", lab_flag=None, computed_flag=None, position=0):
    return StoredResult(
        id=position, report_id=1, position=position, page=1, panel="P", test=test,
        loinc=loinc, value="90", value_num=None, unit=unit, ref_range="65-99 mg/dL",
        lab_flag=lab_flag, computed_flag=computed_flag, source="parser", confirmed=True,
    )


def labels(issues):
    return [i.label for i in issues]


def test_clean_row_has_no_issues():
    assert row_issues(stored(), "mg/dL") == []
    assert row_issues(stored(), None) == []


def test_outside_range_without_lab_flag():
    assert labels(row_issues(stored(computed_flag="H"), None)) == ["No lab flag; outside printed range"]
    assert row_issues(stored(computed_flag="H", lab_flag="H"), None) == []


def test_unit_change():
    assert labels(row_issues(stored(unit="mmol/L"), "mg/dL")) == ["Unit changed from mg/dL"]


def test_missing_loinc():
    assert labels(row_issues(stored(loinc=None), None)) == ["No LOINC code"]


def test_issue_rows_come_first_in_printed_order():
    results = [
        stored("A", position=0),
        stored("B", loinc=None, position=1),
        stored("C", position=2),
        stored("D", computed_flag="L", position=3),
    ]
    order = [r.result.test for r in review_rows(results, {})]
    assert order == ["B", "D", "A", "C"]


def test_previous_unit_looked_up_by_loinc_then_name():
    by_loinc = review_rows([stored(unit="mmol/L")], {"2345-7": "mg/dL"})
    assert by_loinc[0].issues
    by_name = review_rows([stored("NEW TEST", loinc=None, unit="x")], {"NEW TEST": "y"})
    assert "Unit changed from y" in labels(by_name[0].issues)


def test_flag_letter_prefers_our_check():
    assert flag_letter(stored(computed_flag="H", lab_flag="out")) == "H"
    assert flag_letter(stored(lab_flag="LL")) == "L"
    assert flag_letter(stored(lab_flag="out")) == "A"
    assert flag_letter(stored()) is None
    assert flag_word("H") == "High"
    assert flag_word(None) == "In range"
