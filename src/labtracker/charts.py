"""Small SVG charts, drawn on the server so pages need no chart library."""

from collections.abc import Callable

from labtracker.flowsheet import Cell, Column, TestRow
from labtracker.ranges import RefRange


def _domain(row: TestRow) -> tuple[float, float]:
    nums = [c.value_num for c in row.cells if c and c.value_num is not None]
    for c in row.cells:
        if c and c.range:
            nums += [b for b in (c.range.low, c.range.high) if b is not None]
    lo, hi = min(nums), max(nums)
    pad = (hi - lo) * 0.18 or 1
    return lo - pad, hi + pad


def _band_segments(
    row: TestRow, x: Callable[[int], float], left: float, right: float
) -> list[tuple[float, float, Cell, RefRange]]:
    """Spans of the x axis where one printed range applies.

    Consecutive reports with the same range share a span; the band steps
    halfway between the last report with the old range and the first with
    the new one.
    """
    found = [(i, c, r) for i, c in enumerate(row.cells) if c and (r := c.range) and r.numeric]
    runs: list[list[tuple[int, Cell, RefRange]]] = []
    for item in found:
        if runs and runs[-1][-1][1].ref_range == item[1].ref_range:
            runs[-1].append(item)
        else:
            runs.append([item])
    out = []
    for k, run in enumerate(runs):
        x0 = left if k == 0 else (x(runs[k - 1][-1][0]) + x(run[0][0])) / 2
        x1 = right if k == len(runs) - 1 else (x(run[-1][0]) + x(runs[k + 1][0][0])) / 2
        _, cell, rng = run[-1]
        out.append((x0, x1, cell, rng))
    return out


def sparkline(row: TestRow, columns: list[Column], w: int = 96, h: int = 24) -> str:
    if row.text:
        return (
            f'<svg width="{w}" height="{h}" aria-hidden="true"><line x1="2" x2="{w - 2}" '
            f'y1="{h / 2}" y2="{h / 2}" stroke="var(--line-strong)" stroke-width="1.5" '
            f'stroke-dasharray="2 3"/></svg>'
        )
    lo, hi = _domain(row)
    n = len(columns)
    times = [c.collected_on.toordinal() if c.collected_on else None for c in columns]
    known = [t for t in times if t is not None]
    t0, t1 = (min(known), max(known)) if known else (0, 0)

    def x(i: int) -> float:
        t = times[i]
        if t is None or t1 == t0:
            return 2 + (i / max(n - 1, 1)) * (w - 6)
        return 2 + (t - t0) / (t1 - t0) * (w - 6)

    def y(v: float) -> float:
        return h - 2 - (v - lo) / (hi - lo) * (h - 4)

    parts = [f'<svg width="{w}" height="{h}" aria-hidden="true">']
    # Range band, stepping where the printed range changes.
    for x0, x1, _cell, rng in _band_segments(row, x, 0, w):
        top = y(rng.high) if rng.high is not None else 0
        bottom = y(rng.low) if rng.low is not None else h
        parts.append(
            f'<rect x="{x0:.1f}" y="{top:.1f}" width="{x1 - x0:.1f}" '
            f'height="{max(0, bottom - top):.1f}" fill="var(--band)"/>'
        )
    pts = [(x(i), y(c.value_num), c) for i, c in enumerate(row.cells) if c and c.value_num is not None]
    path = " ".join(f"{'L' if k else 'M'}{px:.1f} {py:.1f}" for k, (px, py, _) in enumerate(pts))
    parts.append(
        f'<path d="{path}" fill="none" stroke="var(--muted)" stroke-width="1.4" '
        f'stroke-linejoin="round" stroke-linecap="round"/>'
    )
    for px, py, c in pts[:-1]:
        if c.flag:
            parts.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="1.8" fill="var(--flag)"/>')
    px, py, c = pts[-1]
    fill = "var(--flag)" if c.flag else "var(--ink)"
    parts.append(
        f'<circle cx="{px:.1f}" cy="{py:.1f}" r="3" fill="{fill}" stroke="var(--surface)" stroke-width="1.5"/>'
    )
    parts.append("</svg>")
    return "".join(parts)


def range_bar(row: TestRow, cell: Cell, w: int = 96, h: int = 12) -> str:
    rng = cell.range
    if row.text or cell.value_num is None or not rng or not rng.numeric:
        return (
            f'<svg width="{w}" height="{h}" aria-hidden="true"><rect x="0" y="{h / 2 - 3}" '
            f'width="{w}" height="6" rx="3" fill="var(--band)"/></svg>'
        )
    lo, hi = _domain(row)

    def x(v: float) -> float:
        return max(3, min(w - 3, (v - lo) / (hi - lo) * w))

    a = x(rng.low) if rng.low is not None else 0
    b = x(rng.high) if rng.high is not None else w
    fill = "var(--flag)" if cell.flag else "var(--ink)"
    return (
        f'<svg width="{w}" height="{h}" aria-hidden="true">'
        f'<line x1="0" x2="{w}" y1="{h / 2}" y2="{h / 2}" stroke="var(--line-strong)" stroke-width="1"/>'
        f'<rect x="{a:.1f}" y="{h / 2 - 3}" width="{b - a:.1f}" height="6" rx="2" fill="var(--band)" '
        f'stroke="var(--band-edge)" stroke-width=".8"/>'
        f'<circle cx="{x(cell.value_num):.1f}" cy="{h / 2}" r="4" fill="{fill}" '
        f'stroke="var(--surface)" stroke-width="1.5"/></svg>'
    )


def _nice_step(span: float) -> float:
    for s in (0.05, 0.1, 0.2, 0.25, 0.5, 1, 2, 5, 10, 20, 25, 50, 100, 200, 500):
        if span / s <= 5:
            return s
    return 1000


# Date labels sit at least this many font sizes apart, centre to centre; "Oct '23" is about four wide.
DATE_LABEL_GAP = 4.6


def _spaced(columns: list[int], x: Callable[[int], float], gap: float) -> list[int]:
    """The columns to label, left to right, with no two closer than gap.

    The latest and the earliest are always labelled; between them, a label is
    dropped when it would touch the one after it.
    """
    keep: list[int] = []
    for i in reversed(columns):
        if not keep or x(keep[-1]) - x(i) >= gap:
            keep.append(i)
    if columns and keep[-1] != columns[0] and len(keep) > 1:
        keep[-1] = columns[0]
    return keep[::-1]


# A chart marks each draw that has a note with a line and a number, and the
# page lists the notes by number under it. Numbers closer than this many
# font sizes, centre to centre, would touch, so those marks share a tag
# ("2–4"). The tags are printed in a strip this many units high over the plot.
NOTE_TAG_GAP = 2.4
NOTE_STRIP = 16


def _noted(columns: list[Column]) -> list[tuple[int, int]]:
    """The draws with a note, as (number from 1, index of the column), oldest first.

    Reports collected the same day share their note, and are marked once.
    """
    out: list[tuple[int, int]] = []
    seen = set()
    for i, c in enumerate(columns):
        if c.note and c.collected_on not in seen:
            seen.add(c.collected_on)
            out.append((len(out) + 1, i))
    return out


def noted(columns: list[Column]) -> list[tuple[int, Column]]:
    """The draws with a note, numbered as a chart marks them, to list under it."""
    return [(n, columns[i]) for n, i in _noted(columns)]


def _note_tags(marks: list[tuple[int, float]], gap: float) -> list[tuple[str, float]]:
    """The tag over each mark, as (text, x): marks closer than gap share one, "2–4"."""
    groups: list[list[tuple[int, float]]] = []
    for mark in marks:
        if groups and mark[1] - groups[-1][-1][1] < gap:
            groups[-1].append(mark)
        else:
            groups.append([mark])
    return [
        (str(g[0][0]) if len(g) == 1 else f"{g[0][0]}–{g[-1][0]}", (g[0][1] + g[-1][1]) / 2)
        for g in groups
    ]


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def detail_chart(row: TestRow, columns: list[Column], narrow: bool = False) -> str:
    """Values over time against the printed range, drawn as a stepped band."""
    if row.text:
        return ""
    W, H = (360, 220) if narrow else (1180, 300)
    ml, mr, mt, mb = (34, 12, 14, 28) if narrow else (44, 20, 14, 28)
    fs = 10.5 if narrow else 11.5
    notes = _noted(columns)
    if notes:  # room over the plot for their numbers
        H, mt = H + NOTE_STRIP, mt + NOTE_STRIP
    lo, hi = _domain(row)
    times = [c.collected_on.toordinal() if c.collected_on else None for c in columns]
    known = [t for t in times if t is not None]
    t0, t1 = (min(known), max(known)) if known else (0, 0)
    n = len(columns)

    def x(i: int) -> float:
        t = times[i]
        if t is None or t1 == t0:
            frac = i / max(n - 1, 1) if n > 1 else 0.5
        else:
            frac = (t - t0) / (t1 - t0)
        return ml + frac * (W - ml - mr)

    def y(v: float) -> float:
        return mt + (1 - (v - lo) / (hi - lo)) * (H - mt - mb)

    mono = 'font-family="IBM Plex Mono,ui-monospace,monospace"'
    out = [
        f'<svg class="{"narrow" if narrow else "wide"}" viewBox="0 0 {W} {H}" role="img" '
        f'aria-label="{_esc(row.name)} over time with the reference range as a band">'
    ]

    # Range band, stepping where the printed range changes.
    label = ""
    segments = _band_segments(row, x, ml, W - mr)
    for k, (x0, x1, cell, rng) in enumerate(segments):
        top = y(rng.high) if rng.high is not None else mt
        bottom = y(rng.low) if rng.low is not None else H - mb
        out.append(f'<rect x="{x0:.1f}" y="{top:.1f}" width="{x1 - x0:.1f}" height="{max(0, bottom - top):.1f}" fill="var(--band)"/>')
        for edge, present in ((top, rng.high is not None), (bottom, rng.low is not None)):
            if present:
                out.append(
                    f'<line x1="{x0:.1f}" x2="{x1:.1f}" y1="{edge:.1f}" y2="{edge:.1f}" '
                    f'stroke="var(--band-edge)" stroke-width="1" stroke-dasharray="3 3"/>'
                )
        if k == len(segments) - 1:
            ly = top + 13 if rng.high is not None else bottom - 6
            label = (
                f'<text x="{x1 - 6:.1f}" y="{ly:.1f}" text-anchor="end" font-size="{fs - 0.5}" '
                f'fill="var(--muted)">Range {_esc(cell.ref_range or "")}</text>'
            )

    # Grid and y labels.
    step = _nice_step(hi - lo)
    v = (lo // step + 1) * step
    while v <= hi:
        yy = y(v)
        out.append(f'<line x1="{ml}" x2="{W - mr}" y1="{yy:.1f}" y2="{yy:.1f}" stroke="var(--line)" stroke-width="1"/>')
        out.append(f'<text x="{ml - 8}" y="{yy + 4:.1f}" text-anchor="end" font-size="{fs}" fill="var(--faint)" {mono}>{round(v, 2):g}</text>')
        v += step
    out.append(label)

    # A line at each draw with a note, under the data, and its number over the plot.
    for n, i in notes:
        d = columns[i].collected_on
        assert d is not None  # a note is kept by date
        at = f'x1="{x(i):.1f}" x2="{x(i):.1f}" y1="{mt - 3}" y2="{H - mb}"'
        out.append(
            f"<g><title>{n}. {d:%b} {d.day}, {d.year}: {_esc(columns[i].note or '')}</title>"
            f'<line class="note-mark" {at} stroke="var(--muted)" stroke-width="1" stroke-dasharray="1 3" '
            f'stroke-linecap="round"/>'
            f'<line {at} stroke="transparent" stroke-width="10"/></g>'  # easier to point at
        )
    for text, tx in _note_tags([(n, x(i)) for n, i in notes], NOTE_TAG_GAP * fs):
        tx = max(14.0, min(W - 14.0, tx))
        out.append(
            f'<text class="note-tag" x="{tx:.1f}" y="{mt - 7}" text-anchor="middle" font-size="{fs}" '
            f'font-weight="600" fill="var(--muted)">{text}</text>'
        )

    pts = [(x(i), y(c.value_num), i, c) for i, c in enumerate(row.cells) if c and c.value_num is not None]
    path = " ".join(f"{'L' if k else 'M'}{px:.1f} {py:.1f}" for k, (px, py, _, _) in enumerate(pts))
    out.append(f'<path d="{path}" fill="none" stroke="var(--accent)" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>')
    for px, py, i, c in pts:
        col = columns[i].collected_on
        when = f"{col:%b} {col.day}, {col.year}" if col else "No date"
        tip = f"{when}: {c.value} {c.unit or ''}".strip() + (f", range {c.ref_range}" if c.ref_range else "")
        if c.printed:
            tip += f"; {c.printed.text()}"
        out.append("<g>")
        out.append(f"<title>{_esc(tip)}</title>")
        if c.flag:
            out.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="5" fill="var(--flag)" stroke="var(--surface)" stroke-width="2"/>')
            out.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="7.5" fill="none" stroke="var(--flag)" stroke-width="1" opacity=".6"/>')
        else:
            out.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="4" fill="var(--surface)" stroke="var(--accent)" stroke-width="2"/>')
        out.append("</g>")
    px, py, _, c = pts[-1]
    out.append(f'<text x="{px - 10:.1f}" y="{py - 12:.1f}" text-anchor="end" font-size="{fs + 1}" font-weight="600" fill="var(--ink)" {mono}>{_esc(c.value)}</text>')

    dated = [i for i, colm in enumerate(columns) if colm.collected_on]
    for i in _spaced(dated, x, DATE_LABEL_GAP * fs):
        d = columns[i].collected_on
        assert d is not None
        out.append(f'<text x="{x(i):.1f}" y="{H - 8}" text-anchor="middle" font-size="{fs}" fill="var(--faint)">{d:%b} &#39;{d:%y}</text>')
    out.append("</svg>")
    return "".join(out)
