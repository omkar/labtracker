"""Checks that a running labtracker answers. This is the test after a deploy.

    python scripts/smoke_test.py http://localhost:8001

It asks for the health page, the Results page and the reports API, and
expects the made-up sample reports that staging and production carry.
It exits 0 if all three answer as they should, and 1 if any does not.

Standard library only, so it runs anywhere Python does, the app's own
image included. It prints which checks passed, never what a report holds.
"""

import json
import sys
import time
import urllib.error
import urllib.request


def fetch(url: str) -> str:
    with urllib.request.urlopen(url, timeout=10) as response:
        return response.read().decode()


def health(base: str) -> str | None:
    if json.loads(fetch(f"{base}/health")) != {"status": "ok"}:
        return "did not say ok"
    return None


def results_page(base: str) -> str | None:
    if "Results · labtracker" not in fetch(f"{base}/"):
        return "is not the Results page"
    return None


def reports(base: str) -> str | None:
    saved = [r for r in json.loads(fetch(f"{base}/api/v1/reports")) if r["status"] == "saved"]
    if not saved:
        return "lists no saved report"
    return None


CHECKS = [("/health", health), ("/", results_page), ("/api/v1/reports", reports)]


def failures(base: str) -> list[str]:
    found = []
    for path, check in CHECKS:
        try:
            problem = check(base)
        except (OSError, ValueError, KeyError, TypeError) as error:
            problem = f"failed: {type(error).__name__}"
        print(f"{'FAIL' if problem else 'ok  '}  {path}" + (f" {problem}" if problem else ""))
        if problem:
            found.append(path)
    return found


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: smoke_test.py BASE_URL", file=sys.stderr)
        return 2
    base = argv[1].rstrip("/")
    # A second look after a moment: an app that has only just started can
    # refuse its first request.
    for attempt in range(3):
        if attempt:
            time.sleep(2)
            print("Again:")
        if not failures(base):
            return 0
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
