"""Units: which spellings are one unit, and the few exact conversions the app makes.

A test's row shows one unit. A reading printed in another unit joins it
only under these rules, agreed in the screen design:

1. Convert only by an exact factor, where nothing but the unit differs,
   from the fixed table below. Every entry has its own test.
2. The value, unit and range are stored as printed, and the flag is
   decided on the printed value against the printed range. A converted
   value is for display and the trend only.
3. A converted value is marked, and what was printed is shown with it.
4. Never convert across methods: hs-CRP (30522-7) is not CRP (1988-5),
   and Lp(a) in nmol/L and in mg/dL stay apart, because the factor
   depends on the molecule.
5. Spellings of one unit (x10E3/uL and Thousand/uL) join with no mark,
   because the number is the same.

Every factor here is a power of ten, so a conversion moves the decimal
point and is exact: 0.21 mg/dL is 2.1 mg/L.
"""

import re
from decimal import Decimal

# Spellings of one unit, the first being the one conversions are written in.
SPELLINGS = [
    ("x10E3/uL", "Thousand/uL", "THOUS/MCL"),  # MCL: microliter, on older Quest printouts
    ("x10E6/uL", "Million/uL", "MILL/MCL"),
    ("cells/uL", "CELLS/MCL"),
    ("uIU/mL", "mIU/L"),
]
# A unit and an international unit are one unit for these tests only: an
# enzyme's activity (IU/L and U/L), and insulin, whose units are
# international (uIU/mL and µU/mL).
INTERNATIONAL = {
    "1742-6",  # ALT
    "1920-8",  # AST
    "6768-6",  # alkaline phosphatase
    "20448-7",  # insulin
}
# Exact conversions: (LOINC, from unit, to unit, power of ten from one to the other).
CONVERSIONS = [
    ("1988-5", "mg/dL", "mg/L", 1),  # C-reactive protein, standard assay
    ("751-8", "x10E3/uL", "cells/uL", 3),  # absolute neutrophils
    ("731-0", "x10E3/uL", "cells/uL", 3),  # absolute lymphocytes
    ("742-7", "x10E3/uL", "cells/uL", 3),  # absolute monocytes
    ("711-2", "x10E3/uL", "cells/uL", 3),  # absolute eosinophils
    ("704-7", "x10E3/uL", "cells/uL", 3),  # absolute basophils
]
# A number in a value or range; not one inside a unit, like x10E3/uL or mL/min/1.73.
NUMBER = re.compile(r"(?<![A-Za-z/\d.])\d+(?:\.\d+)?(?![A-Za-z\d])")


def _spelling(unit: str, loinc: str | None) -> str:
    """The unit as conversions are written, for any of its spellings."""
    u = unit.strip().casefold().replace("\u03bc", "u")  # micro: casefold makes the micro sign µ a Greek mu
    for first, *others in SPELLINGS:
        if u in (s.casefold() for s in (first, *others)):
            u = first.casefold()
            break
    if loinc in INTERNATIONAL:
        u = u.replace("iu/", "u/")
    return u


def shift(unit: str, to: str, loinc: str | None) -> int | None:
    """The power of ten that takes a value in unit to one in another unit, for this test.

    0 when they are the same unit, maybe spelled differently. None when the
    value can't be shown in the other unit.
    """
    a, b = _spelling(unit, loinc), _spelling(to, loinc)
    if a == b:
        return 0
    for code, x, y, n in CONVERSIONS:
        if code == loinc and (a, b) == (x.casefold(), y.casefold()):
            return n
        if code == loinc and (a, b) == (y.casefold(), x.casefold()):
            return -n
    return None


def shifted(text: str, n: int, unit: tuple[str, str] | None = None) -> str:
    """Each number in a value or range moved by n decimal places, keeping its precision.

    "0.80" moved by 1 is "8.0"; "2549" moved by -3 is "2.549". unit, as
    (printed, shown), replaces the printed unit where the text has it.
    """
    def move(m: re.Match) -> str:
        places = len(m[0].split(".")[1]) if "." in m[0] else 0
        return f"{Decimal(m[0]).scaleb(n):.{max(places - n, 0)}f}"

    out = NUMBER.sub(move, text)
    if unit is not None:
        out = re.sub(re.escape(unit[0]), unit[1].replace("\\", r"\\"), out, flags=re.I)
    return out
