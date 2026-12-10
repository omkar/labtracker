"""Checks that a running labtracker answers. This is the test after a deploy.

    python scripts/smoke_test.py http://localhost:8001 [/health]

It asks for the health page, the Results page and the reports API, and
expects the made-up sample reports that staging and production carry.
It exits 0 if all three answer as they should, and 1 if any does not.
The health page is at /health unless a second argument says otherwise.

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


def health(url: str) -> str | None:
    if json.loads(fetch(url)) != {"status": "ok"}:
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


def failures(base: str, health_path: str) -> list[str]:
    checks = [
        (health_path, lambda: health(f"{base}{health_path}")),
        ("/", lambda: results_page(base)),
        ("/api/v1/reports", lambda: reports(base)),
    ]
    found = []
    for path, check in checks:
        try:
            problem = check()
        except (OSError, ValueError, KeyError, TypeError) as error:
            problem = f"failed: {type(error).__name__}"
        print(f"{'FAIL' if problem else 'ok  '}  {path}" + (f" {problem}" if problem else ""))
        if problem:
            found.append(path)
    return found


def main(argv: list[str]) -> int:
    if len(argv) not in (2, 3):
        print("usage: smoke_test.py BASE_URL [HEALTH_PATH]", file=sys.stderr)
        return 2
    base = argv[1].rstrip("/")
    health_path = argv[2] if len(argv) == 3 else "/health"
    # A second look after a moment: an app that has only just started can
    # refuse its first request.
    for attempt in range(3):
        if attempt:
            time.sleep(2)
            print("Again:")
        if not failures(base, health_path):
            return 0
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
