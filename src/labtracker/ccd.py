"""Read lab results from C-CDA documents, such as a MyChart record export.

A record export (Kaiser Permanente and other Epic MyChart sites) holds a
CCD XML file per summary or visit. Lab results sit in each file's Results
section (LOINC 30954-2): one organizer per lab order, one observation per
test. The same order is often repeated in several files of one export, so
orders are read once each, by the lab's order id.

Only the Results section is read. The document header, with the patient's
name, address and ids, is never looked at.

Each collection day becomes one Report, so a visit goes through import
review the same way a PDF does. Rows go through parser.build_result, so
censored values, "no result" notes and computed flags work as for PDFs.
"""

from collections.abc import Collection, Iterable
from datetime import date, datetime
from xml.etree.ElementTree import Element
from zoneinfo import ZoneInfo

from defusedxml import ElementTree

from labtracker.loinc import lookup, valid_check_digit
from labtracker.parser import NotReported, Report, build_result, split_unit

LAYOUT = "ccd"
RESULTS_SECTION = "30954-2"
LOINC_SYSTEM = "2.16.840.1.113883.6.1"
XSI_TYPE = "{http://www.w3.org/2001/XMLSchema-instance}type"
NS = {"h": "urn:hl7-org:v3"}

# Exports give times in UTC. A draw is filed under its local day.
DEFAULT_TZ = ZoneInfo("America/Los_Angeles")

# Rows that are inputs to a calculation, not results: eGFR's race.
NOT_RESULTS = {"32624-9"}

# HL7 interpretation codes kept as the lab's flag. "N" (normal) is no flag.
LAB_FLAGS = {"H", "L", "HH", "LL", "A", "AA"}


class NotCcd(ValueError):
    """The data is not a C-CDA document."""


def _text(el: Element | None) -> str:
    return " ".join("".join(el.itertext()).split()) if el is not None else ""


def _name(code: Element | None) -> str | None:
    """A test or order name: the lab's own wording first, then the code's."""
    if code is None:
        return None
    original = code.find("h:originalText", NS)
    # originalText can hold a <reference> to the narrative; its own text is the name.
    if original is not None and original.text and original.text.strip():
        return " ".join(original.text.split())
    return code.get("displayName") or None


def _loinc(code: Element | None) -> str | None:
    """The lab's LOINC code, if it gave one that is well formed."""
    if code is None or code.get("codeSystem") != LOINC_SYSTEM:
        return None
    value = code.get("code")
    return value if value and valid_check_digit(value) else None


def _collected(organizer: Element, tz: ZoneInfo) -> date | None:
    time = organizer.find("h:effectiveTime", NS)
    if time is None:
        return None
    low = time.find("h:low", NS)
    stamp = (low if low is not None else time).get("value")
    if not stamp or len(stamp) < 8:
        return None
    if len(stamp) < 12:  # a day with no time of day
        return datetime.strptime(stamp[:8], "%Y%m%d").date()
    digits, sign, offset = stamp, "", ""
    for s in "+-":
        if s in stamp:
            digits, offset = stamp.split(s, 1)
            sign = s
    when = datetime.strptime(digits[:14].ljust(14, "0"), "%Y%m%d%H%M%S")
    if not sign:
        return when.date()  # local time already
    aware = datetime.strptime(
        f"{when:%Y%m%d%H%M%S}{sign}{offset[:4]}", "%Y%m%d%H%M%S%z"
    )
    return aware.astimezone(tz).date()


def _value(obs: Element) -> tuple[str | None, str | None]:
    """The value as the lab gave it, and its unit if the value carries one."""
    el = obs.find("h:value", NS)
    if el is None or el.get("nullFlavor"):
        return None, None
    kind = el.get(XSI_TYPE, "")
    kind = kind.split(":")[-1]
    if kind == "PQ":
        return el.get("value"), el.get("unit")
    if kind in ("REAL", "INT"):
        return el.get("value"), None
    if kind in ("CD", "CE", "CO"):
        return el.get("displayName") or _name(el) or el.get("code"), None
    if kind == "IVL_PQ":
        # A censored value: "<4" is an interval with no low end.
        low, high = el.find("h:low", NS), el.find("h:high", NS)
        if high is not None and high.get("value") and (low is None or low.get("nullFlavor")):
            cmp = "<=" if high.get("inclusive") == "true" else "<"
            return cmp + high.get("value", ""), high.get("unit")
        if low is not None and low.get("value") and (high is None or high.get("nullFlavor")):
            cmp = ">=" if low.get("inclusive") == "true" else ">"
            return cmp + low.get("value", ""), low.get("unit")
        return None, None
    return _text(el) or None, None  # ST, ED and anything else: its text


def _ref_text(obs: Element) -> str | None:
    """The reference range as printed: its text, or else what stands in its place."""
    rng = obs.find("h:referenceRange/h:observationRange", NS)
    if rng is None:
        return None
    text = _text(rng.find("h:text", NS))
    if text:
        return text
    # Some rows give only a unit where the range goes ("ng/mL").
    value = rng.find("h:value", NS)
    if value is not None and value.get(XSI_TYPE, "").endswith("ST"):
        return _text(value) or None
    return None


def _lab_flag(obs: Element) -> str | None:
    code = obs.find("h:interpretationCode", NS)
    flag = code.get("code") if code is not None else None
    return flag if flag in LAB_FLAGS else None


def _read_order(organizer: Element, report: Report) -> None:
    panel = _name(organizer.find("h:code", NS))
    for obs in organizer.findall("h:component/h:observation", NS):
        code = obs.find("h:code", NS)
        test = _name(code)
        if not test:
            continue  # Epic's stub rows: the accession note and an uncoded type
        loinc = _loinc(code)
        if loinc in NOT_RESULTS:
            continue
        value, unit = _value(obs)
        if value is None:
            report.not_reported.append(NotReported(None, panel, test, "No value in the record"))
            continue
        ref_text, ref_unit = split_unit(_ref_text(obs))
        result = build_result(
            report,
            panel=panel,
            test=test,
            value=value,
            ref_text=ref_text,
            unit=unit or ref_unit,
            lab_flag=_lab_flag(obs),
        )
        if result is not None:
            # The lab's own code wins over our name map; never a guess.
            result.loinc = loinc or lookup(test, panel)


def _orders(data: bytes) -> Iterable[Element]:
    try:
        root = ElementTree.fromstring(data)
    except ElementTree.ParseError as e:
        raise NotCcd("not XML") from e
    if root.tag != "{urn:hl7-org:v3}ClinicalDocument":
        raise NotCcd("not a clinical document")
    for section in root.iter("{urn:hl7-org:v3}section"):
        code = section.find("h:code", NS)
        if code is not None and code.get("code") == RESULTS_SECTION:
            yield from section.findall("h:entry/h:organizer", NS)


def _order_id(organizer: Element) -> str | None:
    """The lab's id for an order, the same in every file and every export."""
    el = organizer.find("h:id", NS)
    if el is None or not el.get("root"):
        return None
    return f'{el.get("root")}^{el.get("extension", "")}'


def orders(documents: Iterable[bytes], tz: ZoneInfo = DEFAULT_TZ) -> dict[str, date | None]:
    """The id of every lab order in the documents, with its collection day."""
    found: dict[str, date | None] = {}
    for data in documents:
        for organizer in _orders(data):
            oid = _order_id(organizer)
            if oid is not None and oid not in found:
                found[oid] = _collected(organizer, tz)
    return found


def read_ccd(
    documents: Iterable[bytes],
    tz: ZoneInfo = DEFAULT_TZ,
    skip: Collection[str] = (),
) -> list[Report]:
    """Read every lab order in the documents, one Report per collection day, oldest first.

    An order found in more than one document is read once. Orders whose ids
    are in skip, such as ones already stored, are left out. Each report
    lists its orders' ids in source_ids. Raises NotCcd if a document is not
    C-CDA XML.
    """
    seen = set(skip)
    by_day: dict[date | None, Report] = {}
    for data in documents:
        for organizer in _orders(data):
            oid = _order_id(organizer)
            if oid is not None:
                if oid in seen:
                    continue
                seen.add(oid)
            day = _collected(organizer, tz)
            report = by_day.setdefault(day, Report(collected=day, layout=LAYOUT))
            if oid is not None:
                report.source_ids.append(oid)
            _read_order(organizer, report)
    days = sorted(by_day, key=lambda d: (d is None, d or date.min))
    return [by_day[d] for d in days if by_day[d].results or by_day[d].not_reported]
