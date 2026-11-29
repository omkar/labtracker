"""Write made-up C-CDA (CCD) files shaped like a patient portal's record export.

    python tests/fixtures/make_ccd_fixture.py

Everything here is invented: the patient, the labs, the ids and the values.
Only the structure follows what an Epic MyChart "Download health summary"
export holds: a Results section (LOINC 30954-2) with one organizer per lab
order and one observation per test, plus the stub rows Epic adds to each
order (the accession number as a comment, an uncoded result type).

It writes two files, the way an export has one big summary plus visit
summaries that repeat some of the same orders:

- ccd_summary.xml: every order, and a Vital signs section to ignore.
- ccd_visit.xml: one order repeated from the summary, unchanged.
"""

from pathlib import Path
from xml.sax.saxutils import escape

OUT = Path(__file__).parent

LOINC = "2.16.840.1.113883.6.1"
ORDER_OID = "2.25.1001"  # made-up roots for order and result ids
RESULT_OID = "2.25.1002"
LAB = "EXAMPLE REGIONAL LABORATORY"


def attrs(**kw: str | None) -> str:
    return "".join(f' {k.rstrip("_")}="{escape(v)}"' for k, v in kw.items() if v is not None)


def code(loinc: str | None, name: str) -> str:
    if loinc:
        return f'<code{attrs(code=loinc, codeSystem=LOINC, codeSystemName="LOINC")}>' \
            f"<originalText>{escape(name)}<reference value=\"#n\" /></originalText></code>"
    return f'<code nullFlavor="UNK"><originalText>{escape(name)}</originalText>' \
        '<translation code="900001" codeSystem="2.25.1003" codeSystemName="Local" /></code>'


def value(kind: str, v: str | None = None, unit: str | None = None) -> str:
    xsi = 'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'
    if kind == "PQ":
        return f'<value xsi:type="PQ"{attrs(value=v, unit=unit)} {xsi} />'
    if kind == "REAL":
        return f'<value xsi:type="REAL"{attrs(value=v)} {xsi} />'
    if kind == "ST":
        return f'<value xsi:type="ST" {xsi}>{escape(v or "")}</value>'
    if kind == "LESS":  # "<v unit", the way Epic codes a censored result
        return (
            f'<value xsi:type="IVL_PQ" {xsi}><low nullFlavor="NINF"{attrs(unit=unit)} '
            f'inclusive="false" /><high{attrs(value=v, unit=unit)} inclusive="false" /></value>'
        )
    if kind == "NULL":
        return f'<value xsi:type="PQ" nullFlavor="NI" {xsi} />'
    raise ValueError(kind)


def ref_range(text: str | None = None, unit_only: str | None = None) -> str:
    if text is None and unit_only is None:
        return ""
    xsi = 'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'
    inner = f"<text>{escape(text)}</text>" if text is not None else ""
    if unit_only is not None:
        inner += f'<value xsi:type="ST" {xsi}>{escape(unit_only)}</value>'
    return f'<referenceRange><observationRange>{inner}<interpretationCode code="N" ' \
        'codeSystem="2.16.840.1.113883.5.83" /></observationRange></referenceRange>'


def test(
    rid: str,
    loinc: str | None,
    name: str,
    val: str,
    ref: str = "",
    flag: str | None = None,
    comment: str | None = None,
) -> str:
    interp = (
        f'<interpretationCode code="{flag}" codeSystem="2.16.840.1.113883.5.83" />'
        if flag else ""
    )
    note = (
        '<entryRelationship typeCode="SUBJ" inversionInd="true"><act classCode="ACT" '
        'moodCode="EVN"><code code="48767-8" codeSystem="2.16.840.1.113883.6.1" />'
        f"<text>{escape(comment)}</text></act></entryRelationship>"
        if comment else ""
    )
    return (
        '<component><observation classCode="OBS" moodCode="EVN">'
        '<templateId root="2.16.840.1.113883.10.20.22.4.2" />'
        f'<id root="{RESULT_OID}" extension="{rid}" />{code(loinc, name)}'
        '<statusCode code="completed" />'
        f"{val}{interp}{note}{ref}</observation></component>"
    )


def stubs(rid: str, accession: str) -> str:
    """The two rows Epic adds to every order: a narrative stub and an uncoded type."""
    xsi = 'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'
    return (
        '<component><observation classCode="OBS" moodCode="EVN">'
        f'<id root="{RESULT_OID}" extension="{rid}" />'
        '<code nullFlavor="UNK"><translation code="NAR" codeSystem="2.25.1004" '
        'codeSystemName="Local.ResultText" /></code><statusCode code="completed" />'
        f'<value xsi:type="ED" {xsi} />'
        '<entryRelationship typeCode="SUBJ" inversionInd="true"><act classCode="ACT" '
        f'moodCode="EVN"><text>ACCESSION: {accession}</text></act></entryRelationship>'
        "</observation></component>"
        '<component><observation classCode="OBS" moodCode="EVN">'
        f'<id root="{RESULT_OID}" extension="{rid}.type" /><code nullFlavor="UNK" />'
        f'<statusCode code="completed" /><value xsi:type="CD" code="16" {xsi} />'
        "</observation></component>"
    )


def order(oid: str, loinc: str | None, name: str, collected: str, rows: list[str]) -> str:
    panel = (
        f'<code{attrs(code=loinc, codeSystem=LOINC, codeSystemName="LOINC")}>'
        f"<originalText>{escape(name)}</originalText></code>"
        if loinc else
        f'<code nullFlavor="UNK"><originalText>{escape(name)}</originalText></code>'
    )
    return (
        '<entry typeCode="DRIV"><organizer classCode="BATTERY" moodCode="EVN">'
        '<templateId root="2.16.840.1.113883.10.20.22.4.1" />'
        f'<id root="{ORDER_OID}" extension="{oid}" />{panel}<statusCode code="completed" />'
        f'<effectiveTime><low value="{collected}" /><high value="{collected}" /></effectiveTime>'
        f'<performer typeCode="PRF"><assignedEntity><representedOrganization><name>{LAB}'
        "</name></representedOrganization></assignedEntity></performer>"
        f'{"".join(rows)}{stubs(oid, "A" + oid)}</organizer></entry>'
    )


# Visit 1: 11:02 AM Pacific, two orders from one draw.
LIPIDS = order("5001", "57698-3", "LIPID PANEL", "20240110190200+0000", [
    test("5001.1", "2093-3", "CHOLESTEROL", value("PQ", "214", "mg/dL"), ref_range("<=199"),
         comment="See the lab's guide for more information."),
    test("5001.2", "2085-9", "HDL", value("PQ", "43", "mg/dL"), ref_range(">=40")),
    test("5001.3", "9830-1", "CHOLESTEROL/HDL RATIO", value("REAL", "5.0"), ref_range("<=4.9")),
    test("5001.4", "43396-1", "CHOLESTEROL, NON-HDL", value("PQ", "171", "mg/dL")),
])
GLUCOSE = order("5002", "2339-0", "GLUCOSE, RANDOM", "20240110190200+0000", [
    test("5002.1", "2345-7", "GLUCOSE, RANDOM", value("PQ", "81", "mg/dL"), ref_range("70 - 140")),
])

# Visit 2: 8:30 PM Pacific on March 4, which is already March 5 in UTC.
CHEM = order("5003", None, "CHEM PANEL", "20240305043000+0000", [
    test("5003.1", "2951-2", "SODIUM", value("REAL", "138"), ref_range("135 - 145 mEq/L")),
    test("5003.2", "3016-3", "TSH", value("REAL", "0.29"), ref_range("0.35 - 4.00 mcIU/mL"),
         flag="L"),
    test("5003.3", "33914-3", "GLOMERULAR FILTRATION RATE", value("REAL", "105"),
         ref_range(">=60 mL/min/BSA")),
    test("5003.4", "32624-9", "RACE", value("ST", "Not given")),
    test("5003.5", "49054-0", "VITAMIN D, 25-HYDROXY, D2", value("LESS", "4", "ng/mL"),
         ref_range(unit_only="ng/mL")),
    test("5003.6", None, "MADE UP INDEX", value("PQ", "2.2", "ratio"), ref_range("0.5 - 3.0")),
    test("5003.7", "1742-6", "ALT", value("NULL"), ref_range("10 - 40 U/L")),
    test("5003.8", "1234-5", "BAD CODE TEST", value("PQ", "7", "U/L"), ref_range("1 - 9")),
])

# Visit 3: two text results, one of them not the expected word.
SWABS = order("5004", "94759-8", "SARS-COV-2, NAA", "20240620170000+0000", [
    test("5004.1", "94309-2", "SARS-COV-2, QUALITATIVE, NAA", value("ST", "Not Detected"),
         ref_range("Not Detected")),
])
STREP = order("5005", "78012-2", "STREP A, RAPID", "20240620170000+0000", [
    test("5005.1", "78012-2", "STREP A ANTIGEN", value("ST", "Positive"), ref_range("Negative")),
])

VITALS = (
    '<section><code code="8716-3" codeSystem="2.16.840.1.113883.6.1" displayName="Vital signs" />'
    "<title>Vital signs</title>"
    '<entry><organizer classCode="CLUSTER" moodCode="EVN"><id root="2.25.1005" extension="1" />'
    '<code code="46680005" codeSystem="2.16.840.1.113883.6.96" /><statusCode code="completed" />'
    '<effectiveTime value="20240110190200+0000" /><component><observation classCode="OBS" '
    'moodCode="EVN"><code code="8867-4" codeSystem="2.16.840.1.113883.6.1" />'
    '<value xsi:type="PQ" value="64" unit="/min" '
    'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" /></observation></component>'
    "</organizer></entry></section>"
)


def document(title: str, sections: str) -> str:
    # The header holds the patient's details; the reader must never read them.
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<ClinicalDocument xmlns="urn:hl7-org:v3" xmlns:sdtc="urn:hl7-org:sdtc">'
        f'<code code="34133-9" codeSystem="2.16.840.1.113883.6.1" /><title>{title}</title>'
        '<recordTarget><patientRole><id root="2.25.1006" extension="MRN-000000" />'
        "<patient><name><given>Testy</given><family>Patient</family></name></patient>"
        "</patientRole></recordTarget>"
        f"<component><structuredBody>{sections}</structuredBody></component></ClinicalDocument>\n"
    )


def results(*orders: str) -> str:
    return (
        '<component><section><templateId root="2.16.840.1.113883.10.20.22.2.3.1" />'
        '<code code="30954-2" codeSystem="2.16.840.1.113883.6.1" />'
        "<title>Results</title><text>Narrative copy of the results.</text>"
        f'{"".join(orders)}</section></component>'
    )


def main() -> None:
    summary = document(
        "Patient Health Summary",
        f"<component>{VITALS}</component>{results(LIPIDS, GLUCOSE, CHEM, SWABS, STREP)}",
    )
    visit = document("Summary of Care", results(LIPIDS))
    (OUT / "ccd_summary.xml").write_text(summary)
    (OUT / "ccd_visit.xml").write_text(visit)


if __name__ == "__main__":
    main()
