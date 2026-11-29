import pytest

from labtracker.loinc import BY_PANEL_AND_TEST, BY_TEST, lookup, valid_check_digit

ALL_CODES = list(BY_TEST.values()) + list(BY_PANEL_AND_TEST.values())


@pytest.mark.parametrize("code", ALL_CODES)
def test_codes_have_valid_check_digit(code):
    assert valid_check_digit(code)


def test_check_digit_catches_typos():
    assert valid_check_digit("2093-3")
    assert not valid_check_digit("2093-4")
    assert not valid_check_digit("2039-3")
    assert not valid_check_digit("not-a-code")


def test_urine_tests_do_not_get_serum_codes():
    assert lookup("GLUCOSE", "COMPREHENSIVE METABOLIC PANEL") == "2345-7"
    assert lookup("GLUCOSE", "URINALYSIS, COMPLETE") == "25428-4"
    assert lookup("PROTEIN", "URINALYSIS, COMPLETE") == "20454-5"
    assert lookup("ALBUMIN", "URINALYSIS, MICROSCOPIC") is None


def test_electrophoresis_albumin_has_its_own_code():
    assert lookup("ALBUMIN", "COMPREHENSIVE METABOLIC PANEL") == "1751-7"
    assert lookup("ALBUMIN", "PROTEIN ELECTROPHORESIS") == "2862-1"
    assert lookup("ALBUMIN", "PROTEIN ELECTROPHORESIS, SERUM") == "2862-1"
    assert lookup("SOMETHING NEW", "PROTEIN ELECTROPHORESIS") is None


def test_renamed_tests_share_a_code():
    assert lookup("TSH W/REFLEX TO FT4") == lookup("TSH") == lookup("TSH, 3RD GENERATION") == "3016-3"
    assert lookup("Total Cholesterol") == lookup("CHOLESTEROL, TOTAL")


def test_a_hospital_labs_thyroid_names_share_quests_codes():
    # A 2025 hospital report names the same tests its own way.
    assert lookup("Free T4") == lookup("T4, FREE") == "3024-7"
    assert lookup("Free T3") == lookup("T3, FREE") == "3051-0"
    assert lookup("Thyroid Peroxidase Ab") == lookup("THYROID PEROXIDASE ANTIBODIES") == "8099-4"
    assert lookup("Thyroglobulin Antibody") == lookup("THYROGLOBULIN ANTIBODIES") == "8098-6"
    assert lookup("Est GFR (CKD-EPI 2021)") == lookup("EGFR") == "98979-8"


def test_thyroglobulin_is_not_its_antibody():
    assert lookup("Thyroglobulin") == "3013-0"
    assert lookup("Thyroglobulin") != lookup("Thyroglobulin Antibody")
    assert lookup("Calcitonin") == "1992-7"


def test_egfr_equations_stay_apart():
    # CKD-EPI 2009 (race-based) and 2021 are different results.
    assert lookup("eGFR NON-AFR. AMERICAN") != lookup("EGFR")
    # MDRD, on 2006-2007 Quest printouts: a third equation, a third code.
    assert len({lookup("GFR ESTIMATED"), lookup("eGFR NON-AFR. AMERICAN"), lookup("EGFR")}) == 3

