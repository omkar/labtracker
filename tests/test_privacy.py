"""Checks that nothing personal gets committed.

Two rules:

- The only PDFs in the repo are the generated ones in tests/fixtures/.
- No tracked file, and no text inside a fixture PDF, contains a word from
  the blocklist (your name, date of birth, address, account numbers).

The blocklist itself must never be committed. Put it in
private/blocklist.txt, one entry per line, or in the PRIVACY_BLOCKLIST
environment variable, one entry per line. CI reads it from a repository
secret. With no blocklist, the second check is skipped.
"""

import os
import subprocess
from pathlib import Path

import pdfplumber
import pytest

ROOT = Path(__file__).resolve().parent.parent
BLOCKLIST_FILE = ROOT / "private" / "blocklist.txt"


def tracked_files() -> list[str]:
    try:
        out = subprocess.run(
            ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True
        ).stdout
    except (FileNotFoundError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout")
    return [p for p in out.decode().split("\0") if p]


def blocklist() -> list[str]:
    text = os.environ.get("PRIVACY_BLOCKLIST", "")
    if BLOCKLIST_FILE.exists():
        text += "\n" + BLOCKLIST_FILE.read_text()
    return [w.strip().lower() for w in text.splitlines() if w.strip()]


def test_only_fixture_pdfs_are_tracked():
    pdfs = [p for p in tracked_files() if p.lower().endswith(".pdf")]
    stray = [p for p in pdfs if not p.startswith("tests/fixtures/")]
    assert stray == [], f"PDFs outside tests/fixtures/: {stray}"


def test_nothing_under_private_is_tracked():
    assert [p for p in tracked_files() if p.startswith("private/")] == []


def test_no_blocked_words_in_repo():
    words = blocklist()
    if not words:
        pytest.skip("no blocklist (private/blocklist.txt or PRIVACY_BLOCKLIST)")

    hits = []
    for rel in tracked_files():
        path = ROOT / rel
        if not path.is_file():
            continue
        if rel.lower().endswith(".pdf"):
            with pdfplumber.open(path) as pdf:
                text = "\n".join(page.extract_text() or "" for page in pdf.pages)
        else:
            try:
                text = path.read_text()
            except UnicodeDecodeError:
                continue  # other binary files
        lowered = text.lower()
        # Report the file only, never the word, so the log stays clean.
        if any(w in lowered for w in words):
            hits.append(rel)
    assert hits == [], f"blocked words found in: {hits}"
