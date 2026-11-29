"""One reader per lab report layout.

A reader is a module with:

    LAYOUT = "short-name"
    def detects(pdf) -> bool       # is this PDF in my layout?
    def read(pdf, report) -> None  # fill report.results, .collected, ...

To support a new lab or layout, add a module here and list it in READERS.
The first reader that detects the PDF reads it; the Quest patient report
reader is the fallback, since it flags any table it can't read.
"""

from labtracker.readers import boston_heart, quest_patient, quest_portal, scan

# scan first: a scanned PDF has no text for the others to detect.
READERS = [scan, boston_heart, quest_portal]
FALLBACK = quest_patient


def pick_reader(pdf):
    for reader in READERS:
        if reader.detects(pdf):
            return reader
    return FALLBACK
