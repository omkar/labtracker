"""Fill a database with the made-up sample reports, for the public demo.

    DATABASE_URL=... python -m labtracker.demo

It refuses to touch a database that holds anything other than the sample
reports, so it can't be pointed at real results by mistake.
"""

import sys

from labtracker import db, sample_data


class NotADemoDatabase(Exception):
    pass


def load(conn) -> int:
    db.init_db(conn)
    other = conn.execute(
        "SELECT count(*) AS n FROM reports WHERE file_sha256 NOT LIKE 'sample-%%'"
    ).fetchone()["n"]
    if other:
        raise NotADemoDatabase(
            f"This database has {other} report(s) that are not sample data. Nothing was changed."
        )
    conn.execute("DELETE FROM reports")
    return len(sample_data.load(conn))


def main() -> int:
    with db.connect() as conn:
        try:
            n = load(conn)
        except NotADemoDatabase as e:
            print(e, file=sys.stderr)
            return 1
    print(f"Loaded {n} made-up reports.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
