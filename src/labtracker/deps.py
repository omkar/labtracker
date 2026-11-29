"""FastAPI dependencies shared by the pages and the JSON API."""

import os
from collections.abc import Iterator

from fastapi import HTTPException

from labtracker import db


def demo_mode() -> bool:
    """LABTRACKER_DEMO=1 runs read-only: no import, and a made-up-data line."""
    return os.environ.get("LABTRACKER_DEMO") == "1"


def no_demo() -> None:
    # In the demo, import doesn't exist rather than being switched off.
    if demo_mode():
        raise HTTPException(status_code=404)


def get_conn() -> Iterator[db.Conn]:
    with db.connect() as conn:
        yield conn
