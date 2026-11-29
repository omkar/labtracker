"""Print the results the parser finds in a report.

    python -m labtracker private/report.pdf
"""

import sys

from labtracker.parser import parse_report


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: python -m labtracker REPORT.pdf", file=sys.stderr)
        return 2
    report = parse_report(argv[0])
    print(f"Collected: {report.collected}")
    for r in report.results:
        mark = "OUT" if r.out_of_range else ""
        print(f"{mark:3}  {r.test:32} {r.value:>10} {r.unit or '':16} {r.ref_range or ''}")
    print(f"{len(report.results)} results, {sum(r.out_of_range for r in report.results)} out of range")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
