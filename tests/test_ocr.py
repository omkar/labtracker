"""Preparing a scanned page for OCR: straightening it, and cleaning shaded rows.

The pages here are drawn with rectangles, so these tests need no fonts and
no Tesseract. A "line of text" is a row of 3-pixel strokes, the way a fax
prints a monospace font.
"""

import random

from PIL import Image, ImageDraw, ImageOps

from labtracker import ocr

W, H = 1700, 2200


def text_line(draw: ImageDraw.ImageDraw, x0: int, x1: int, y: int, rng: random.Random) -> None:
    """Words of capitals: vertical strokes 3 pixels wide and 16 tall, with bars across."""
    x = x0
    while x < x1:
        for _ in range(rng.randint(3, 9)):  # a word
            draw.rectangle([x, y, x + 2, y + 15], fill=0)
            draw.rectangle([x, y, x + 12, y + 1], fill=0)
            draw.rectangle([x + 10, y, x + 12, y + 15], fill=0)
            x += 20
        x += 20  # the space after it


def page(lines: int = 40, seed: int = 1) -> Image.Image:
    rng = random.Random(seed)
    img = Image.new("L", (W, H), 255)
    draw = ImageDraw.Draw(img)
    for i in range(lines):
        y = 200 + i * 45
        # Columns, as on a report: a name, a value, a range.
        text_line(draw, 100, 100 + rng.randint(160, 360), y, rng)
        text_line(draw, 700, 700 + rng.randint(40, 80), y, rng)
        text_line(draw, 1100, 1100 + rng.randint(120, 260), y, rng)
    return img


def halftone(img: Image.Image, top: int, bottom: int) -> None:
    """A shaded band, the way a fax prints gray: dots 3 pixels across and 2 down, 40% ink."""
    draw = ImageDraw.Draw(img)
    for i, y in enumerate(range(top, bottom, 3)):
        for x in range(60 + (i % 2) * 2, W - 60, 5):
            draw.rectangle([x, y, x + 2, y + 1], fill=0)


def ink_rows(img: Image.Image, x0: int, x1: int) -> list[int]:
    """The rows of the image with ink between x0 and x1."""
    region = img.crop((x0, 0, x1, img.height)).point(lambda v: 255 if v < 128 else 0)
    profile = region.resize((1, img.height), Image.Resampling.BOX).tobytes()
    return [y for y, v in enumerate(profile) if v]


def test_a_straight_page_is_left_as_it_is():
    img = page()
    assert ocr.skew(img) == 0.0
    assert ocr.straighten(img, 0.0, native=True) is img


def test_a_tilted_page_is_measured():
    img = page()
    for tilt in (2.0, -1.5, 0.8):
        tilted = img.rotate(tilt, resample=Image.Resampling.BICUBIC, fillcolor=255)
        # The angle that straightens it, so the opposite of its tilt.
        assert abs(ocr.skew(tilted) + tilt) <= 0.1, tilt


def test_a_small_tilt_is_left_alone():
    # Under a fifth of a degree, a line drifts less than a pixel across a column.
    tilted = page().rotate(0.1, resample=Image.Resampling.BICUBIC, fillcolor=255)
    assert ocr.skew(tilted) == 0.0


def test_straightening_puts_a_line_back_on_its_row():
    img = Image.new("L", (W, H), 255)
    ImageDraw.Draw(img).rectangle([100, 1000, 1600, 1001], fill=0)
    tilted = img.rotate(2.0, resample=Image.Resampling.NEAREST, fillcolor=255)
    assert len(ink_rows(tilted, 100, 1600)) > 40  # 1500 pixels at 2 degrees climb 52 rows
    straight = ocr.straighten(tilted, -2.0, native=True)
    assert straight.size == tilted.size  # so words keep their place in points
    assert len(ink_rows(straight, 150, 1550)) <= 3


def test_straightening_a_native_rendering_adds_no_gray():
    # Tesseract reads a fax best as it was sent: pixels are moved, not blended.
    tilted = page().rotate(2.0, resample=Image.Resampling.NEAREST, fillcolor=255).point(
        lambda v: 0 if v < 128 else 255)
    straight = ocr.straighten(tilted, -2.0, native=True)
    assert set(straight.tobytes()) <= {0, 255}


def test_a_shaded_band_is_found():
    img = page()
    halftone(img, 1000, 1040)
    [(top, bottom)] = ocr.halftone_bands(img)
    assert top * H <= 1000 and bottom * H >= 1038
    assert (bottom - top) * H < 60


def test_a_page_of_text_has_no_shaded_band():
    assert ocr.halftone_bands(page()) == []
    assert ocr.halftone_bands(page(lines=46, seed=7)) == []


def test_cleaning_a_band_keeps_the_text_and_drops_the_dots():
    img = page(lines=0)
    draw = ImageDraw.Draw(img)
    halftone(img, 1000, 1040)
    rng = random.Random(3)
    text_line(draw, 100, 400, 1012, rng)  # printed over the dots
    bands = ocr.halftone_bands(img)
    clean = ocr.descreen(img, bands, 0.0, radius=1.2, threshold=50)
    # Between the words, the dots are gone; the strokes of the words are still there.
    assert ink_rows(clean, 900, 1500) == []
    assert len(ink_rows(clean, 100, 400)) >= 12
    assert ocr.descreen(img, [], 0.0, radius=1.2, threshold=50) is img


def test_words_are_straightened_as_the_page_is():
    # OCR reads the page as scanned; the words' places are moved as straighten moves the pixels.
    img = Image.new("L", (W, H), 255)
    ImageDraw.Draw(img).rectangle([1400, 1000, 1419, 1015], fill=0)
    straight = ocr.straighten(img, 2.0, native=True)
    rows = ink_rows(straight, 1390, 1430)
    [w] = ocr.straighten_words([{"text": "201", "x0": 1400, "x1": 1420, "top": 1000, "bottom": 1016}], 2.0, W)
    assert abs(w["top"] - rows[0]) <= 1 and abs(w["bottom"] - (rows[-1] + 1)) <= 1
    assert (w["x0"], w["x1"], w["text"]) == (1400, 1420, "201")
    assert ocr.straighten_words([{"x0": 5, "x1": 9, "top": 1, "bottom": 2}], 0.0, W) == [
        {"x0": 5, "x1": 9, "top": 1, "bottom": 2}]


def test_a_band_on_a_tilted_page_is_cleaned_along_its_tilt():
    img = page()
    halftone(img, 1000, 1040)
    tilted = img.rotate(2.0, resample=Image.Resampling.NEAREST, fillcolor=255)
    bands = ocr.halftone_bands(ocr.straighten(tilted, -2.0, native=True))
    assert len(bands) == 1
    clean = ocr.descreen(tilted, bands, -2.0, radius=1.2, threshold=50)
    assert ocr.halftone_bands(ocr.straighten(clean, -2.0, native=True)) == []
    # The rest of the page is as it was.
    assert clean.crop((0, 0, W, 900)).tobytes() == tilted.crop((0, 0, W, 900)).tobytes()
    assert clean.crop((0, 1150, W, H)).tobytes() == tilted.crop((0, 1150, W, H)).tobytes()


# --- The cells of a ruled table, cleaned one by one ----------------------------


def light_gray(img: Image.Image) -> None:
    """A light gray, the way a fax prints it: single dots, a few to a row, every few rows."""
    for y in range(img.height):
        for x in range(img.width):
            if (y % 9 == 2 and x % 8 == 4) or (y % 9 == 7 and x % 4 == 0 and x % 12 != 8):
                img.putpixel((x, y), 0)


def dark_gray(img: Image.Image) -> None:
    """A dark gray: a checker of dots."""
    for y in range(img.height):
        for x in range(img.width):
            if (x + y) % 2:
                img.putpixel((x, y), 0)


def strokes(draw: ImageDraw.ImageDraw, fill: int) -> None:
    """Three strokes 3 pixels wide, as a fax prints the digits of a value."""
    for x in (40, 52, 64):
        draw.rectangle([x, 15, x + 2, 34], fill=fill)
        draw.rectangle([x, 15, x + 8, 17], fill=fill)


def test_a_light_gray_cells_dots_melt_away_and_its_text_stays():
    cell = Image.new("L", (120, 50), 255)
    light_gray(cell)
    strokes(ImageDraw.Draw(cell), 0)
    for scale in (2, 3, 4):
        out, (left, top) = ocr.clean_cell(cell, scale, light=1.0)
        # What is left is the strokes, with the margin round them.
        box = ImageOps.invert(out).getbbox()
        assert box is not None
        x0, y0 = (left + box[0]) / scale, (top + box[1]) / scale
        x1, y1 = (left + box[2]) / scale, (top + box[3]) / scale
        assert 38 <= x0 <= 41 and 72 <= x1 <= 75 and 13 <= y0 <= 16 and 34 <= y1 <= 37


def test_a_dark_gray_cells_white_text_is_read_as_black_on_white():
    cell = Image.new("L", (120, 50), 255)
    dark_gray(cell)
    strokes(ImageDraw.Draw(cell), 255)
    out, (left, top) = ocr.clean_cell(cell, 3)
    box = ImageOps.invert(out).getbbox()
    assert box is not None
    assert 36 <= (left + box[0]) / 3 <= 42 and 70 <= (left + box[2]) / 3 <= 77
    # The strokes are ink now, the gray round them is white.
    assert out.getpixel((round((41 * 3) - left), round((25 * 3) - top))) == 0
    assert out.getpixel((round((47 * 3) - left), round((25 * 3) - top))) == 255


def test_a_blank_cell_is_none_shaded_or_not():
    assert ocr.clean_cell(Image.new("L", (120, 50), 255), 3) is None
    shaded = Image.new("L", (120, 50), 255)
    light_gray(shaded)
    assert ocr.clean_cell(shaded, 3) is None
    assert ocr.clean_cell(Image.new("L", (0, 0), 255), 3) is None


def test_a_white_cells_text_is_kept_as_it_is():
    cell = Image.new("L", (120, 50), 255)
    strokes(ImageDraw.Draw(cell), 0)
    out, (left, top) = ocr.clean_cell(cell, 2)
    assert (left, top) == (2 * 40 - 2 * ocr.CELL_MARGIN, 2 * 15 - 2 * ocr.CELL_MARGIN)
    assert out.size == (2 * (33 + 2 * ocr.CELL_MARGIN), 2 * (20 + 2 * ocr.CELL_MARGIN))
