"""The Results screen: every test as a row, every saved report as a column."""

from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal

from labtracker import units
from labtracker.db import Conn
from labtracker.ranges import RefRange, parse_range
from labtracker.review import flag_word

MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def short_date(d: date | None) -> str:
    return f"{MONTHS[d.month - 1]} '{d:%y}" if d else "no date"


@dataclass
class Column:
    report_id: int
    collected_on: date | None
    scanned: bool = False  # read from a scanned copy, with OCR
    note: str | None = None  # what the person wrote about the day it was collected
    by_hand: bool = False  # written out in a results file, not read from a lab's report


@dataclass
class Printed:
    """A reading as the lab printed it, kept beside the same reading shown in its row's unit."""

    value: str
    unit: str
    ref_range: str | None
    shift: int  # the power of ten from the printed unit to the row's

    def text(self, with_range: bool = True) -> str:
        rng = f", range {self.ref_range}" if with_range and self.ref_range else ""
        return f"printed as {self.value} {self.unit}{rng}"

    @property
    def factor(self) -> str:
        return f"×{10 ** self.shift}" if self.shift > 0 else f"÷{10 ** -self.shift}"


@dataclass
class Cell:
    value: str
    value_num: float | None
    unit: str | None
    ref_range: str | None
    flag: str | None  # H, L, A or None: ours if we have one, else the lab's
    lab_flag: str | None = None
    computed_flag: str | None = None
    report_id: int | None = None
    # Set when the reading was printed in another unit and is shown converted
    # to the row's (see labtracker.units). The flag stays the one decided on
    # the printed value against the printed range.
    printed: Printed | None = None

    @property
    def flag_source(self) -> str:
        """Plain words on who flagged it, for the detail table."""
        if not self.flag:
            return ""
        if self.lab_flag:
            return "lab flag" if self.computed_flag or not self.range or not self.range.numeric else "lab flag, inside printed range"
        return "outside printed range, no lab flag"

    @property
    def range(self) -> RefRange | None:
        return parse_range(self.ref_range) if self.ref_range else None


@dataclass
class TestRow:
    key: str  # LOINC code, or the printed name when there is none
    name: str
    loinc: str | None
    panel: str | None
    cells: list[Cell | None]
    range_changed_on: date | None = None

    @property
    def latest_index(self) -> int:
        return max(i for i, c in enumerate(self.cells) if c is not None)

    @property
    def latest(self) -> Cell:
        cell = self.cells[self.latest_index]
        assert cell is not None  # latest_index only points at a reading
        return cell

    @property
    def unit(self) -> str | None:
        return self.latest.unit

    @property
    def text(self) -> bool:
        """True when no reading has a number (e.g. NEGATIVE)."""
        return all(c is None or c.value_num is None for c in self.cells)


@dataclass
class Panel:
    name: str
    rows: list[TestRow] = field(default_factory=list)

    @property
    def flagged_now(self) -> int:
        return sum(1 for r in self.rows if r.cells[-1] and r.cells[-1].flag)


@dataclass
class Flowsheet:
    columns: list[Column]
    rows: list[TestRow]

    @property
    def latest(self) -> Column:
        return self.columns[-1]

    def latest_flagged(self) -> list[TestRow]:
        return [r for r in self.rows if r.cells[-1] and r.cells[-1].flag]

    def latest_count(self) -> int:
        return sum(1 for r in self.rows if r.cells[-1])

    def panel_names(self) -> list[str]:
        return list(dict.fromkeys(r.panel or "Other tests" for r in self.rows))

    def panels(self, show: str = "all", panel: str = "", query: str = "") -> list[Panel]:
        groups: dict[str, Panel] = {}
        q = query.strip().lower()
        for r in self.rows:
            name = r.panel or "Other tests"
            if show == "out" and not (r.cells[-1] and r.cells[-1].flag):
                continue
            if panel and name != panel:
                continue
            if q and q not in r.name.lower() and q != (r.loinc or ""):
                continue
            groups.setdefault(name, Panel(name)).rows.append(r)
        return list(groups.values())


def _flag(lab_flag: str | None, computed_flag: str | None) -> str | None:
    if computed_flag:
        return computed_flag
    if lab_flag:
        return {"H": "H", "HH": "H", "L": "L", "LL": "L"}.get(lab_flag, "A")
    return None


def build(conn: Conn) -> Flowsheet | None:
    """Saved, confirmed results only. None when there are no saved reports."""
    reports = conn.execute(
        "SELECT r.id, r.collected_on,"
        " EXISTS (SELECT 1 FROM results x WHERE x.report_id = r.id AND x.source = 'ocr') AS scanned,"
        " coalesce(r.layout = 'results-file', false) AS by_hand,"
        " n.note"
        " FROM reports r LEFT JOIN draw_notes n ON n.collected_on = r.collected_on"
        " WHERE r.status = 'saved'"
        " ORDER BY r.collected_on NULLS FIRST, r.id"
    ).fetchall()
    if not reports:
        return None
    columns = [
        Column(r["id"], r["collected_on"], r["scanned"], r["note"], r["by_hand"]) for r in reports
    ]
    index = {c.report_id: i for i, c in enumerate(columns)}

    results = conn.execute(
        """
        SELECT x.report_id, x.position, x.panel, x.test, x.loinc, x.value, x.value_num,
               x.unit, x.ref_range, x.lab_flag, x.computed_flag, x.value_cmp
        FROM results x JOIN reports r ON r.id = x.report_id
        WHERE r.status = 'saved' AND x.confirmed
        """
    ).fetchall()

    rows: dict[str, TestRow] = {}
    order: dict[str, tuple[int, int]] = {}
    for x in results:
        key = x["loinc"] or x["test"]
        col = index[x["report_id"]]
        row = rows.get(key)
        if row is None:
            row = rows[key] = TestRow(key, x["test"], x["loinc"], x["panel"], [None] * len(columns))
        value_num = float(x["value_num"]) if x["value_num"] is not None else None
        if x["value_cmp"]:
            # "<10" is not a point to plot or subtract from; show it as printed.
            value_num = None
        row.cells[col] = Cell(
            x["value"], value_num, x["unit"], x["ref_range"],
            _flag(x["lab_flag"], x["computed_flag"]),
            x["lab_flag"], x["computed_flag"], x["report_id"],
        )
        # Name, panel and order come from the newest report the test is on.
        if key not in order or col >= order[key][0]:
            row.name, row.panel = x["test"], x["panel"]
            order[key] = (col, x["position"])

    for row in rows.values():
        _convert(row)
        row.range_changed_on = _range_changed_on(row, columns)

    # Panels in the order printed on the newest report, older-only tests after.
    ordered = sorted(rows.values(), key=lambda r: (-order[r.key][0], order[r.key][1]))
    panel_rank = {p: i for i, p in enumerate(dict.fromkeys(r.panel for r in ordered))}
    ordered.sort(key=lambda r: panel_rank[r.panel])
    return Flowsheet(columns, ordered)


def _convert(row: TestRow) -> None:
    """Show each reading printed in another unit in the row's unit, where units.py allows.

    The row's unit is its newest reading's. A reading that can't be
    converted keeps its own unit; a spelling of the same unit needs nothing.
    """
    target = row.latest.unit
    for i, c in enumerate(row.cells):
        if c is None or not c.unit or not target:
            continue
        n = units.shift(c.unit, target, row.loinc)
        if not n:
            continue
        row.cells[i] = replace(
            c,
            value=units.shifted(c.value, n),
            value_num=float(Decimal(repr(c.value_num)).scaleb(n)) if c.value_num is not None else None,
            unit=target,
            ref_range=units.shifted(c.ref_range, n, (c.unit, target)) if c.ref_range else None,
            printed=Printed(c.value, c.unit, c.ref_range, n),
        )


def _range_changed_on(row: TestRow, columns: list[Column]) -> date | None:
    """When the latest printed range first appeared, if an earlier report printed another."""
    seen = [(i, c.ref_range) for i, c in enumerate(row.cells) if c is not None and c.ref_range]
    changed = None
    for (i, rng), (_, prev) in zip(seen[1:], seen[:-1], strict=True):
        if rng != prev:
            changed = i
    return columns[changed].collected_on if changed is not None else None


def cell_title(row: TestRow, cell: Cell | None, column: Column) -> str:
    when = f"{column.collected_on:%b} {column.collected_on.day}, {column.collected_on.year}" if column.collected_on else "an undated report"
    if cell is None:
        return f"{row.name}: not tested on {when}"
    unit = f" {cell.unit}" if cell.unit else ""
    rng = f" Range {cell.ref_range}." if cell.ref_range else ""
    scan = ", scanned copy" if column.scanned else ""
    printed = f"; {cell.printed.text()}, converted {cell.printed.factor}" if cell.printed else ""
    hand = ", entered by hand" if column.by_hand else ""
    return f"{row.name} {cell.value}{unit}, {flag_word(cell.flag).lower()}.{rng} {when}{scan}{printed}{hand}"


def find_row(fs: Flowsheet, key: str) -> TestRow | None:
    return next((r for r in fs.rows if r.key == key), None)


def previous_index(row: TestRow, i: int) -> int | None:
    for j in range(i - 1, -1, -1):
        if row.cells[j] is not None:
            return j
    return None


def change(row: TestRow, i: int) -> str | None:
    """Signed change from the previous reading, with the precision printed."""
    j = previous_index(row, i)
    if j is None:
        return None
    a, b = row.cells[j], row.cells[i]
    if a is None or b is None or a.value_num is None or b.value_num is None:
        return None
    places = max(_places(a.value), _places(b.value))
    d = round(b.value_num - a.value_num, places)
    if d == 0:
        return "±0" if places == 0 else "±" + f"{0:.{places}f}"
    sign = "+" if d > 0 else "\u2212"
    return f"{sign}{abs(d):.{places}f}"


def _places(value: str) -> int:
    return len(value.split(".", 1)[1]) if "." in value else 0
