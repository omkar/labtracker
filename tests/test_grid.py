"""Finding ruled tables in a picture of a page.

The pages are drawn with lines and rectangles, so these tests need no
fonts and no Tesseract.
"""

from PIL import Image, ImageDraw

from labtracker import grid


def ruled(draw: ImageDraw.ImageDraw, xs: list[int], ys: list[int], width: int = 2) -> None:
    """A grid of rules: one across at each of ys, one down at each of xs."""
    for y in ys:
        draw.rectangle([xs[0], y, xs[-1] + width - 1, y + width - 1], fill=0)
    for x in xs:
        draw.rectangle([x, ys[0], x + width - 1, ys[-1] + width - 1], fill=0)


def blank(w: int = 1200, h: int = 900) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    img = Image.new("L", (w, h), 255)
    return img, ImageDraw.Draw(img)


def test_a_grid_has_its_rows_and_columns():
    img, draw = blank()
    ruled(draw, [100, 300, 400, 520], [100, 150, 200, 250])
    [table] = grid.tables(img)
    assert len(table.rows) == 3
    assert [round(c.at) for c in table.rows[0].columns] == [100, 300, 400, 520]
    assert (round(table.top), round(table.bottom), round(table.left), round(table.right)) == (100, 250, 100, 520)


def test_a_cells_box_keeps_clear_of_its_rules():
    img, draw = blank()
    ruled(draw, [100, 300, 400], [100, 150, 200], width=3)
    [table] = grid.tables(img)
    boxes = table.rows[0].cells()
    assert len(boxes) == 2
    x0, top, x1, bottom = boxes[0]
    # Rules 3 pixels thick, at 100-102 and 300-302 across, 100-102 and 150-152 down;
    # the box's right and bottom edges are exclusive.
    assert img.crop(boxes[0]).getextrema() == (255, 255)
    assert (x0, top, x1, bottom) == (104, 104, 298, 148)


def test_tables_apart_are_found_apart_top_to_bottom():
    img, draw = blank()
    ruled(draw, [100, 300, 500], [500, 550, 600])
    ruled(draw, [100, 250, 400, 500], [100, 140, 180])
    ruled(draw, [700, 900, 1100], [100, 140])  # beside the first, with other ends
    found = grid.tables(img)
    assert [(round(t.top), round(t.left)) for t in found] == [(100, 100), (100, 700), (500, 100)]
    assert [len(t.rows[0].columns) for t in found] == [4, 3, 3]


def test_a_row_can_merge_cells():
    # A header row with one wide cell over two columns.
    img, draw = blank()
    ruled(draw, [100, 500], [100, 150, 200])
    for x in (250, 380):
        draw.rectangle([x, 150, x + 1, 201], fill=0)
    [table] = grid.tables(img)
    assert [len(r.columns) for r in table.rows] == [2, 4]


def test_two_boxes_side_by_side_share_their_edge():
    # Boxes printed side by side leave two rules a few pixels apart: one column edge.
    img, draw = blank()
    ruled(draw, [100, 300], [100, 150])
    ruled(draw, [305, 500], [100, 150])
    [table] = grid.tables(img)
    assert [int(c.at) for c in table.rows[0].columns] == [100, 300, 500]


def test_a_rule_broken_by_a_speck_is_one_rule():
    img, draw = blank()
    ruled(draw, [100, 300, 500], [100, 150, 200])
    draw.rectangle([400, 100, 402, 101], fill=255)  # a gap in the top rule
    [table] = grid.tables(img)
    assert len(table.rows) == 2 and round(table.rows[0].top.end) >= 500


def test_a_filled_block_and_dots_are_not_rules():
    img, draw = blank()
    draw.rectangle([100, 100, 500, 140], fill=0)  # a black bar, as behind a title
    for y in range(300, 400, 3):  # a shaded box with no rules round it
        for x in range(100, 500, 4):
            draw.point((x, y), fill=0)
    assert grid.tables(img) == []


def test_rules_not_joined_down_are_not_a_table():
    img, draw = blank()
    for y in (100, 150, 200):
        draw.rectangle([100, y, 500, y + 1], fill=0)
    assert grid.tables(img) == []


def test_a_box_with_no_rules_inside_is_a_table_of_one_cell():
    img, draw = blank()
    ruled(draw, [100, 500], [100, 300])
    [table] = grid.tables(img)
    assert len(table.rows) == 1 and len(table.rows[0].cells()) == 1
