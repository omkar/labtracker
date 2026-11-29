"""Read words from scanned report pages with Tesseract.

A scanned PDF has no text layer, only a picture of each page. Tesseract
reads the picture, and each word comes back with its box, in PDF points
like pdfplumber's words, so a reader can find columns the same way.

OCR can misread a digit and still give a value that looks right ("5.8"
read as "0.8"). To catch that, each page is read in more than one pass,
from different renderings, and a reader compares what the passes saw in a
cell (see cell_text and passes_agree). Every value read this way still
needs a person to confirm it against the scan before it is saved. To make
that a glance, strip() cuts a picture of a row's printed line from the
scan, to be shown beside what was read from it.

A page scanned from paper can sit a degree or two askew, enough for a
value to drift onto the next row's line across a wide table. Tesseract
reads the page as scanned, which it does best, and the words it finds are
moved to where they would be on the page straightened (see skew and
straighten_words). A shaded row, which a fax prints as a field of dots,
hides its text from OCR: the dots are found (see halftone_bands) and
blurred away in that band only, before Tesseract reads the page.
"""

import io
import math
import os
import re
import shutil
import subprocess
import tempfile
from array import array
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

Word = dict[str, Any]


class OcrUnavailable(RuntimeError):
    """Tesseract is not installed, so a scanned report can't be read."""


@dataclass
class Pass:
    """How to render a page and run Tesseract over it."""

    name: str
    native: bool  # render at the scan's own resolution, without smoothing
    psm: str  # Tesseract page segmentation mode
    # How a shaded band is cleaned: the blur's radius, in the scan's own
    # pixels, and the gray below which a blurred pixel is ink (see descreen).
    descreen: tuple[float, int] = (1.2, 50)


# The first pass is the one a reader builds rows from; the others check it.
# Rendering at the scan's own resolution without smoothing reads old fax
# printouts best. The others differ in rendering or in how Tesseract splits
# the page, so they tend to make different mistakes.
# The smooth pass cleans shaded bands harder: it keeps thinner strokes
# less well, but loses fewer letters to the dots.
PASSES = [
    Pass("native", native=True, psm="6"),
    Pass("native-columns", native=True, psm="4"),
    Pass("smooth", native=False, psm="6", descreen=(1.8, 75)),
]
SMOOTH_DPI = 300
MAX_DPI = 400

# A strip of a printed line is this many pixels tall, whatever the scan's
# resolution, and is shown at half that so it is sharp on a dense screen.
STRIP_HEIGHT = 36
STRIP_GAP = 0.6  # space left between the parts of a line, in line heights
STRIP_GRAYS = 4  # a scan is black on white: a few grays keep the edges smooth
CAPS_AND_DIGITS = re.compile(r"[A-Z0-9.]{2,}")

# A page is searched for tilt up to this many degrees either way. Below
# MIN_SKEW it is left as it is: a fax comes out straight, and a fifth of a
# degree moves a line less than a pixel across a column.
MAX_SKEW = 5.0
MIN_SKEW = 0.2
SKEW_WIDTH = 600  # the page is measured for tilt at this width, in pixels

# A shaded band is a run of rows where at least this share of the width is
# dots: ink in runs of at most DOT pixels across and down. Strokes of text
# run longer one way or the other. The band is cleaned a few rows beyond.
HALFTONE_SHARE = 0.2
DOT = 4
HALFTONE_GAP = 6  # rows: a band's text can break its run of dotted rows
HALFTONE_MIN = 8  # rows: fewer is a dotted rule, not a shaded row
HALFTONE_MARGIN = 6


@dataclass
class CellPass:
    """How to read the cells of a ruled table (see read_cells)."""

    name: str
    scale: int  # each cell is enlarged this many times: a grid's small print reads better large
    smooth: float  # a blur, in pixels of the scan, that rounds off a fax's jagged edges once enlarged
    light: float  # the blur, in pixels of the scan, that melts a light gray cell's dots into the white
    psm: str


# Each cell is read in more than one pass, as a page is, so a reader can
# compare them. They differ in how large the cells are drawn and how much
# they are blurred. Smoothing a white cell more loses the decimal point of
# a small "3.5 - 5.1" ("35-51"); on a fax's jagged print, it is the size
# that changes what Tesseract misreads. A light gray cell's dots melt
# away under a blur of about a pixel; how much is best differs from cell
# to cell, so the passes differ in that too, and outvote each one's
# mistakes. (Measured on the 54 light gray cells of a real HeartLab report
# and its test copy: each pass alone misreads up to 2, the vote none.
# Taking the dots out one by one, as specks, read worse.)
CELL_PASSES = [
    CellPass("x3", 3, 0.0, 1.0, "6"),
    CellPass("x4", 4, 0.0, 0.8, "6"),
    CellPass("x2", 2, 0.0, 1.2, "6"),
    CellPass("x3-smooth", 3, 0.4, 1.2, "6"),
]
# A shaded cell has dots of ink with no ink beside them (above, below,
# left or right): a light gray prints a few, a dark gray, as a checker, a
# share of the cell many times this. Text has almost none.
SHADED = 0.008
DARK = 0.1
CELL_BLUR = 1.2  # pixels of the scan: blurs a dark cell's dots into an even gray
CELL_MARGIN = 6  # pixels of the scan, kept round a cell's ink
CELL_GAP = 24  # pixels between cells on the sheet Tesseract reads
# What a cell that holds a number, a range or a bound can print. Told only
# these, Tesseract stops reading a "5" as "S" or a "7" as "/".
NUMBER_CHARS = "0123456789.-<>=*"


@dataclass
class OcrPage:
    number: int
    width: float
    height: float
    passes: list[list[Word]] = field(default_factory=list)
    # The first pass's picture of the page, straightened and otherwise as
    # scanned: words, rows and strips are placed on it.
    image: Image.Image | None = None

    @property
    def words(self) -> list[Word]:
        return self.passes[0]

    @cached_property
    def cap_height(self) -> float:
        """How tall capitals and digits are on this page, in points.

        Taken from words with no lowercase letters or descenders, such as
        values, so every strip cut from the page is cut to the same size.
        """
        heights = sorted(
            w["bottom"] - w["top"] for w in self.words if CAPS_AND_DIGITS.fullmatch(w["text"])
        )
        return heights[len(heights) // 2] if heights else 7.0


def available() -> bool:
    return shutil.which("tesseract") is not None


def is_scanned(pdf) -> bool:
    """True if no page has text to extract, only images."""
    return bool(pdf.pages) and all(not p.chars for p in pdf.pages)


def read_pdf(pdf) -> list[OcrPage]:
    if not available():
        raise OcrUnavailable("tesseract is not installed")
    with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(max_workers=4) as pool:
        jobs = []
        for page in pdf.pages:
            # The first pass's rendering says how the page is tilted and where it is shaded.
            first = _render(page, PASSES[0])
            angle = skew(first)
            straight = straighten(first, angle, native=True)
            bands = halftone_bands(straight)
            for p in PASSES:
                path = Path(tmp) / f"{page.page_number}-{p.name}.png"
                image = first if p is PASSES[0] else _render(page, p)
                # The scan's own resolution is the scale of the blur.
                radius, threshold = p.descreen
                descreen(image, bands, angle, radius * image.width / first.width, threshold).save(path)
                # The first pass's picture is kept, to cut strips of lines from: as
                # printed, so a person checks a value against the scan, not our cleaning.
                kept = straight if p is PASSES[0] else None
                jobs.append((page, pool.submit(_tesseract, path, p.psm), kept, angle))
        pages: dict[int, OcrPage] = {}
        for page, job, kept, angle in jobs:
            out = pages.setdefault(
                page.page_number, OcrPage(page.page_number, float(page.width), float(page.height))
            )
            if kept is not None:
                out.image = kept
            words, image_width = job.result()
            scale = float(page.width) / image_width
            out.passes.append([_scaled(w, scale) for w in straighten_words(words, angle, image_width)])
    return [pages[n] for n in sorted(pages)]


def _render(page, p: Pass) -> Image.Image:
    dpi = SMOOTH_DPI
    if p.native and page.images:
        # The scan's own horizontal resolution, so each scanned pixel maps to one pixel.
        dpi = page.images[0]["srcsize"][0] / float(page.width) * 72
    dpi = min(dpi, MAX_DPI)
    return page.to_image(resolution=dpi, antialias=not p.native).original.convert("L")


def skew(image: Image.Image) -> float:
    """The angle, in degrees counterclockwise, that straightens the page's lines.

    The page is turned through a range of angles; where its lines are
    level, the ink in each row stacks up and the rows between are empty, so
    the ink from one row to the next changes most sharply. 0.0 for a page
    tilted less than MIN_SKEW.
    """
    ink = ImageOps.invert(image.convert("L"))
    small = ink.resize((SKEW_WIDTH, max(1, round(ink.height * SKEW_WIDTH / ink.width))), Image.Resampling.BOX)

    def sharpness(angle: float) -> float:
        turned = small.rotate(angle, resample=Image.Resampling.BILINEAR) if angle else small
        rows = turned.convert("F").resize((1, turned.height), Image.Resampling.BOX)
        profile = array("f", rows.tobytes())
        return sum((b - a) ** 2 for a, b in zip(profile, profile[1:], strict=False))

    steps = round(MAX_SKEW / 0.25)
    best = max((i * 0.25 for i in range(-steps, steps + 1)), key=lambda a: (sharpness(a), -abs(a)))
    best = max((best + i * 0.05 for i in range(-5, 6)), key=lambda a: (sharpness(a), -abs(a)))
    return round(best, 2) if abs(best) >= MIN_SKEW else 0.0


def straighten(image: Image.Image, angle: float, native: bool) -> Image.Image:
    """The page with its lines made level: each column of pixels moved up or down.

    Shearing rather than turning the page levels the lines, which is what
    lines up a row across the columns; the letters keep their tilt, which
    is too slight to matter. A rendering at the scan's own resolution has
    its pixels moved whole, never blended, so a fax stays black and white.
    The page keeps its size, so words keep their place in points.
    """
    if not angle:
        return image
    t = math.tan(math.radians(angle))
    resample = Image.Resampling.NEAREST if native else Image.Resampling.BICUBIC
    # The pixel at (x, y) comes from (x, y + t*x - t*width/2): the middle column stays put.
    return image.transform(image.size, Image.Transform.AFFINE, (1, 0, 0, t, 1, -t * image.width / 2),
                           resample=resample, fillcolor=255)


def straighten_words(words: list[Word], angle: float, width: int) -> list[Word]:
    """Words read from a page as scanned, placed where straighten would put them.

    Each word moves up or down with the column of pixels at its middle;
    width is the page's, in the words' pixels.
    """
    if not angle:
        return words
    t = math.tan(math.radians(angle))
    out = []
    for w in words:
        dy = t * ((w["x0"] + w["x1"]) / 2 - width / 2)
        out.append({**w, "top": w["top"] - dy, "bottom": w["bottom"] - dy})
    return out


def _kernel(across: bool, scale: int) -> ImageFilter.Kernel:
    """A run of 5 pixels across or down, through the middle of a 5x5 kernel."""
    return ImageFilter.Kernel((5, 5), [1 if (i // 5 == 2 if across else i % 5 == 2) else 0 for i in range(25)],
                              scale=scale)


def halftone_bands(image: Image.Image) -> list[tuple[float, float]]:
    """Where the page is shaded with dots, as (top, bottom) fractions of its height, top first.

    For a rendering at the scan's own resolution, straightened. Dots are
    ink in runs of at most DOT pixels both across and down; a letter's
    strokes are longer one way or the other (see HALFTONE_SHARE).
    """
    ink = image.convert("L").point(lambda v: 255 if v < 128 else 0)

    def opening(across: bool) -> Image.Image:
        """The ink in runs longer than DOT this way."""
        core = ink.filter(_kernel(across, DOT + 1)).point(lambda v: 255 if v == 255 else 0)
        return core.filter(_kernel(across, 1)).point(lambda v: 255 if v else 0)

    dots = ImageChops.subtract(ink, ImageChops.lighter(opening(True), opening(False)))
    shares = dots.resize((1, dots.height), Image.Resampling.BOX).tobytes()
    hot = [v / 255 >= HALFTONE_SHARE for v in shares]
    bands = []
    y = 0
    while y < len(hot):
        if not hot[y]:
            y += 1
            continue
        top = y
        while y < len(hot) and any(hot[y:y + HALFTONE_GAP]):
            y += 1
        if y - top >= HALFTONE_MIN:
            bands.append((max(top - HALFTONE_MARGIN, 0) / image.height,
                          min(y + HALFTONE_MARGIN, image.height) / image.height))
    return bands


def descreen(image: Image.Image, bands: list[tuple[float, float]], angle: float, radius: float,
             threshold: int) -> Image.Image:
    """The page with its shaded bands cleaned: the dots blurred to a light gray and dropped, the text kept.

    The page is as scanned, tilted by what angle straightens; bands are
    where halftone_bands found them on it straightened, so each is cleaned
    along its tilt. Text is printed solid over the dots, so it stays darker
    than threshold once blurred, and the dots don't. The rest of the page
    is untouched.
    """
    if not bands:
        return image
    t = math.tan(math.radians(angle))
    w, h = image.size
    cleaned = image.filter(ImageFilter.GaussianBlur(radius)).point(lambda v: 0 if v < threshold else 255)
    mask = Image.new("L", image.size, 0)
    draw = ImageDraw.Draw(mask)
    for top, bottom in bands:
        # A band level on the straightened page runs on the scan from y + t*(x - w/2), at column x.
        left, right = -t * w / 2, t * w / 2
        draw.polygon([(0, top * h + left), (w, top * h + right), (w, bottom * h + right), (0, bottom * h + left)],
                     fill=255)
    return Image.composite(cleaned, image, mask)


def _tesseract(path: Path, psm: str, *config: str) -> tuple[list[Word], int]:
    proc = subprocess.run(
        ["tesseract", str(path), "-", "--psm", psm, *(a for c in config for a in ("-c", c)), "tsv"],
        capture_output=True, text=True, check=True, timeout=120,
        # One thread each: the passes already run side by side.
        env={**os.environ, "OMP_THREAD_LIMIT": "1"},
    )
    words: list[Word] = []
    image_width = 1
    for row in proc.stdout.splitlines()[1:]:
        cols = row.split("\t")
        if len(cols) < 12:
            continue
        level, left, top, width, height = (int(c) for c in (cols[0], *cols[6:10]))
        if level == 1:
            image_width = width
        text = cols[11].strip()
        if level != 5 or not text:
            continue
        words.append({
            "text": text,
            "x0": left, "x1": left + width, "top": top, "bottom": top + height,
            "conf": float(cols[10]),
            "line": tuple(int(c) for c in cols[2:5]),  # block, paragraph, line
        })
    return words, image_width


def _scaled(w: Word, scale: float) -> Word:
    return {**w, **{k: w[k] * scale for k in ("x0", "x1", "top", "bottom")}}


def lines(words: list[Word]) -> list[list[Word]]:
    """Words grouped into printed lines, top to bottom, each left to right.

    Uses Tesseract's own line split, which copes with pen marks that reach
    across two lines (a circled value) better than grouping by position.
    """
    by_line: dict[tuple, list[Word]] = {}
    for w in words:
        by_line.setdefault(w["line"], []).append(w)
    out = [sorted(line, key=lambda w: w["x0"]) for line in by_line.values()]
    return sorted(out, key=lambda line: sorted((w["top"] + w["bottom"]) / 2 for w in line)[len(line) // 2])


def cell_text(words: list[Word], x0: float, x1: float, top: float, bottom: float) -> str:
    """The text of the words whose centre falls in the box."""
    inside = [
        w for w in words
        if x0 <= (w["x0"] + w["x1"]) / 2 <= x1 and top <= (w["top"] + w["bottom"]) / 2 <= bottom
    ]
    return " ".join(w["text"] for w in sorted(inside, key=lambda w: w["x0"]))


def same_text(a: str, b: str) -> bool:
    """Equal once spacing is ignored: passes split words differently."""
    return a.replace(" ", "") == b.replace(" ", "")


@dataclass
class Strip:
    png: bytes
    width: int  # pixels
    height: int


def strip(page: OcrPage, runs: list[tuple[float, float]], top: float, bottom: float) -> Strip | None:
    """A picture of one printed line, cut from the page's scan.

    runs are the stretches of the line to keep, as (x0, x1) in points, and
    top and bottom bound the line. Each run is cut out and they are set
    side by side, a short gap apart, so the wide space between a report's
    columns doesn't push the value out of sight. None if there is no scan.
    """
    if page.image is None or not runs or bottom <= top:
        return None
    kx = page.image.width / page.width  # pixels per point
    ky = page.image.height / page.height
    scale = STRIP_HEIGHT / (bottom - top)  # strip pixels per point
    gap = round(STRIP_HEIGHT * STRIP_GAP)
    pieces = []
    for x0, x1 in runs:
        box = (round(x0 * kx), round(top * ky), round(x1 * kx), round(bottom * ky))
        width = max(1, round((x1 - x0) * scale))
        pieces.append(page.image.crop(box).convert("L").resize(
            (width, STRIP_HEIGHT), Image.Resampling.LANCZOS
        ))
    width = sum(p.width for p in pieces) + gap * (len(pieces) + 1)
    out = Image.new("L", (width, STRIP_HEIGHT), 255)
    x = gap
    for piece in pieces:
        out.paste(piece, (x, 0))
        x += piece.width + gap
    step = 255 / (STRIP_GRAYS - 1)
    out = out.point(lambda v: round(round(v / step) * step))
    buf = io.BytesIO()
    out.save(buf, format="PNG", optimize=True)
    return Strip(buf.getvalue(), out.width, out.height)


def clean_cell(image: Image.Image, scale: int, smooth: float = 0.0,
               light: float = CELL_BLUR) -> tuple[Image.Image, tuple[int, int]] | None:
    """One cell of a ruled table, enlarged scale times, as black text on white. None if it is blank.

    A cell printed light gray is blurred by light pixels, which spreads its
    dots, each on its own, too thin to stay ink, while a letter's strokes
    stay. One printed dark gray, with its text in white, is blurred to an
    even gray, and its text, lighter than the gray, is kept as black on
    white. A white cell is only smoothed, by smooth pixels. The picture is
    cut to the cell's ink, with a margin; the cut's top left corner, in the
    enlarged pixels, comes with it.
    """
    image = image.convert("L")
    if not image.width or not image.height:
        return None
    ink = image.point(lambda v: 255 if v < 128 else 0)
    beside = ink.filter(ImageFilter.Kernel((3, 3), [0, 1, 0, 1, 0, 1, 0, 1, 0], scale=1))
    dots = _share(ImageChops.subtract(ink, beside.point(lambda v: 255 if v else 0)))
    big = image.resize((image.width * scale, image.height * scale), Image.Resampling.BICUBIC)
    if dots >= DARK:
        blurred = big.filter(ImageFilter.GaussianBlur(CELL_BLUR * scale))
        line = (_median(blurred) + 255) / 2  # white text is lighter than this; the gray around it darker
        out = blurred.point(lambda v: 0 if v > line else 255)
    else:
        blur = light if dots >= SHADED else smooth
        out = big.filter(ImageFilter.GaussianBlur(blur * scale)) if blur else big
        out = out.point(lambda v: 0 if v < 128 else 255)
    if dots >= SHADED:
        # At a shaded cell's edges the blur takes in what lies outside the
        # gray, and leaves marks there: a cell's text stands clear of its edges.
        edge = round(2 * CELL_BLUR * scale)
        out = ImageOps.expand(out.crop((edge, edge, out.width - edge, out.height - edge)), edge, fill=255)
    box = ImageOps.invert(out).getbbox()
    if box is None:
        return None
    m = CELL_MARGIN * scale
    left, top = max(box[0] - m, 0), max(box[1] - m, 0)
    return out.crop((left, top, min(box[2] + m, out.width), min(box[3] + m, out.height))), (left, top)


def _share(ink: Image.Image) -> float:
    """The share of an image's pixels that are ink (255)."""
    return sum(ink.histogram()[1:]) / (ink.width * ink.height)


def _median(image: Image.Image) -> int:
    counts = image.histogram()
    half, total = image.width * image.height / 2, 0
    for value, n in enumerate(counts):
        total += n
        if total >= half:
            return value
    return 255


def read_cells(image: Image.Image, boxes: list[tuple[int, int, int, int]],
               numbers: bool = False) -> list[list[list[Word] | None]]:
    """The words in each box of a page's picture, as each of CELL_PASSES reads them.

    Returns [pass][box]: the box's words, placed in the picture's pixels,
    or None for a blank box. Each box is cleaned on its own (clean_cell),
    and the boxes are set one under another on a sheet that Tesseract
    reads at once, so its words fall in their box's slot. With numbers,
    every box is read as holding only NUMBER_CHARS.
    """
    if not available():
        raise OcrUnavailable("tesseract is not installed")
    config = [f"tessedit_char_whitelist={NUMBER_CHARS}"] if numbers else []
    with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(max_workers=len(CELL_PASSES)) as pool:
        jobs = [pool.submit(_read_sheet, image, boxes, p, Path(tmp) / f"{p.name}.png", config)
                for p in CELL_PASSES]
        return [job.result() for job in jobs]


def text_of(words: list[Word] | None) -> str | None:
    """A cell's words, as read_cells gives them, as one text, line by line; None for a blank cell."""
    if words is None:
        return None
    return " ".join(w["text"] for w in sorted(words, key=lambda w: (w["line"], w["x0"])))


def _read_sheet(image: Image.Image, boxes, p: CellPass, path: Path, config: list[str]) -> list[list[Word] | None]:
    cleaned = [clean_cell(image.crop(box), p.scale, p.smooth, p.light) for box in boxes]
    shown = [c for c, _ in filter(None, cleaned)]
    if not shown:
        return [None] * len(boxes)
    sheet = Image.new("L", (max(c.width for c in shown) + 2 * CELL_GAP,
                            sum(c.height + CELL_GAP for c in shown) + CELL_GAP), 255)
    tops = []
    y = CELL_GAP
    for c in shown:
        sheet.paste(c, (CELL_GAP, y))
        tops.append(y)
        y += c.height + CELL_GAP
    sheet.save(path)
    words, _ = _tesseract(path, p.psm, *config)
    out: list[list[Word] | None] = []
    slots = iter(zip(shown, tops, strict=True))
    for box, found in zip(boxes, cleaned, strict=True):
        if found is None:
            out.append(None)
            continue
        cell, top = next(slots)
        left, cut_top = found[1]
        inside = [w for w in words if top <= (w["top"] + w["bottom"]) / 2 < top + cell.height]
        # From the sheet back to the page's picture.
        dx, dy = CELL_GAP - left, top - cut_top
        out.append([{**w, "x0": box[0] + (w["x0"] - dx) / p.scale, "x1": box[0] + (w["x1"] - dx) / p.scale,
                     "top": box[1] + (w["top"] - dy) / p.scale, "bottom": box[1] + (w["bottom"] - dy) / p.scale}
                    for w in inside])
    return out
