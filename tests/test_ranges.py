import pytest

from labtracker.ranges import parse_range


def test_low_high():
    r = parse_range("65-99 mg/dL")
    assert (r.low, r.high, r.unit) == (65, 99, "mg/dL")
    assert r.contains(65) and r.contains(99)
    assert not r.contains(100)


def test_less_than_is_exclusive():
    r = parse_range("<200 mg/dL")
    assert r.high == 200 and r.low is None
    assert r.contains(199)
    assert not r.contains(200)


def test_or_equal_is_inclusive():
    r = parse_range("> OR = 40 mg/dL")
    assert r.low == 40
    assert r.contains(40)
    assert not r.contains(39.9)

    r = parse_range("< OR = 2.00 IU/L")
    assert r.contains(2.0)
    assert not r.contains(2.01)


def test_calc_note_is_not_a_unit():
    assert parse_range("6-22 (calc)").unit is None
    assert parse_range("1.9-3.7 g/dL (calc)").unit == "g/dL"


@pytest.mark.parametrize("text", ["NEGATIVE", "SEE NOTE", ""])
def test_text_ranges_are_not_numeric(text):
    assert not parse_range(text).numeric


@pytest.mark.parametrize("text", ["<=13.5 umol/L", "< or = 13.5 umol/L", "≤13.5 umol/L"])
def test_other_ways_of_writing_or_equal(text):
    r = parse_range(text)
    assert r.high == 13.5 and r.high_inclusive
    assert r.unit == "umol/L"


def test_en_dash_range():
    r = parse_range("14.0–30.0 µg/mL")
    assert (r.low, r.high, r.unit) == (14.0, 30.0, "µg/mL")


def test_flag_plain_values():
    r = parse_range("65-99 mg/dL")
    assert r.flag(64) == "L"
    assert r.flag(100) == "H"
    assert r.flag(80) is None
    assert parse_range("NEGATIVE").flag(1) is None


def test_flag_censored_values():
    # "<10" against "<75": every value it stands for is in range.
    assert parse_range("<75 nmol/L").flag(10, "<") is None
    # "<10" against "10-50": all of it is below the range.
    assert parse_range("10-50").flag(10, "<") == "L"
    # "<=10" against "10-50" may be exactly 10, which is in range.
    assert parse_range("10-50").flag(10, "<=") is None
    # "<20" against "10-50" may or may not be in range: don't flag.
    assert parse_range("10-50").flag(20, "<") is None
    # ">100" against "<90" is all above.
    assert parse_range("<90").flag(100, ">") == "H"
    assert parse_range("<90").flag(90, ">=") == "H"
    assert parse_range("< OR = 90").flag(90, ">=") is None

