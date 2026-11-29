"""Helpers for reading words and lines from a pdfplumber page."""

LINE_TOLERANCE = 2  # points; words this close vertically share a line


def lines(page) -> list[list[dict]]:
    words = page.extract_words(extra_attrs=["fontname", "size", "non_stroking_color"])
    words.sort(key=lambda w: (round(w["top"]), w["x0"]))
    out: list[list[dict]] = []
    for w in words:
        # Values and reference text on one row can differ in top by a point or so.
        if out and abs(out[-1][0]["top"] - w["top"]) <= LINE_TOLERANCE:
            out[-1].append(w)
        else:
            out.append([w])
    return [sorted(line, key=lambda w: w["x0"]) for line in out]


def text(words) -> str:
    return " ".join(w["text"] for w in words)


def is_bold(w) -> bool:
    return "bold" in w["fontname"].lower()


def is_red(w) -> bool:
    color: tuple[float, ...] = tuple(w.get("non_stroking_color") or ())
    if len(color) != 3:
        return False
    r, g, b = color
    return r > 0.6 and g < 0.4 and b < 0.4


def first_page_text(pdf, pages: int = 1) -> str:
    return "\n".join((p.extract_text() or "") for p in pdf.pages[:pages])
