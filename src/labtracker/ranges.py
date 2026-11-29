"""Parse reference range text like "65-99 mg/dL" or "> OR = 40 mg/dL"."""

import re
from dataclasses import dataclass

NUM = r"(\d+(?:\.\d+)?)"

# "<", "< OR =", "<=", "≤" and their ">" forms, as labs print them.
COMPARATOR = r"(<|>|≤|≥)\s*(OR\s*=\s*|=\s*)?"


def comparator(symbol: str, or_equal: bool) -> str:
    """Normalize a printed comparator to one of <, <=, >, >=."""
    base = {"≤": "<", "≥": ">"}.get(symbol, symbol)
    return base + ("=" if or_equal or symbol in "≤≥" else "")


@dataclass
class RefRange:
    raw: str
    low: float | None = None
    high: float | None = None
    low_inclusive: bool = True
    high_inclusive: bool = True
    unit: str | None = None

    @property
    def numeric(self) -> bool:
        return self.low is not None or self.high is not None

    def contains(self, value: float) -> bool:
        if self.low is not None:
            if value < self.low or (value == self.low and not self.low_inclusive):
                return False
        if self.high is not None:
            if value > self.high or (value == self.high and not self.high_inclusive):
                return False
        return True

    def surely_contains(self, value: float, cmp: str | None = None) -> bool:
        """True if the value, or every value a censored one like "<1.0" stands for, is in range."""
        if not self.numeric:
            return False
        if cmp is None:
            return self.contains(value)
        if cmp.startswith("<"):
            bound, inclusive, other = self.high, self.high_inclusive, self.low
            return other is None and bound is not None and (
                value < bound or (value == bound and (cmp == "<" or inclusive))
            )
        bound, inclusive, other = self.low, self.low_inclusive, self.high
        return other is None and bound is not None and (
            value > bound or (value == bound and (cmp == ">" or inclusive))
        )

    def flag(self, value: float, cmp: str | None = None) -> str | None:
        """"H" or "L" if the value is outside this range, else None.

        cmp is set for a censored value such as "<10" (cmp "<", value 10).
        Such a value is flagged only when every number it stands for is
        outside the range; if it may be in range, it is not flagged.
        """
        if not self.numeric:
            return None
        if cmp is None:
            if self.contains(value):
                return None
            return "L" if self.low is not None and value <= self.low else "H"
        if cmp.startswith("<"):
            # Stands for anything below value (or equal, for "<=").
            if self.low is not None and (
                value < self.low
                or (value == self.low and (cmp == "<" or not self.low_inclusive))
            ):
                return "L"
            return None
        # ">" or ">=": anything above value.
        if self.high is not None and (
            value > self.high
            or (value == self.high and (cmp == ">" or not self.high_inclusive))
        ):
            return "H"
        return None


def _unit(rest: str) -> str | None:
    rest = re.sub(r"\(calc\)", "", rest, flags=re.I).strip()
    return rest or None


def parse_range(text: str) -> RefRange:
    raw = text.strip()

    m = re.match(rf"^{NUM}\s*[-–]\s*{NUM}\s*(.*)$", raw)
    if m:
        return RefRange(raw, low=float(m[1]), high=float(m[2]), unit=_unit(m[3]))

    m = re.match(rf"^{COMPARATOR}{NUM}\s*(.*)$", raw, flags=re.I)
    if m:
        op = comparator(m[1], bool(m[2]))
        num, rest = float(m[3]), m[4]
        if op.startswith("<"):
            return RefRange(raw, high=num, high_inclusive=op == "<=", unit=_unit(rest))
        return RefRange(raw, low=num, low_inclusive=op == ">=", unit=_unit(rest))

    # Text ranges such as "NEGATIVE". No numbers to compare against.
    return RefRange(raw)
