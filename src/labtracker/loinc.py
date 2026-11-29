"""Map report test names to LOINC codes.

Small on purpose: only tests we have seen in reports. Add entries as new
reports come in, and check each code at https://loinc.org before adding it.

All codes below were checked against the LOINC table (via the NLM Clinical
Tables API) in November 2026: the code exists, and its component, specimen
and property (mass, moles, units, presence) match what the report prints.
Where we couldn't confirm one code, the test is left without one.
"""

# Keyed by test name as printed on the report. Quest prints names in capitals
# and Boston Heart in mixed case, so both spellings appear. Two names with the
# same code are the same measurement, and the flowsheet shows them as one row.
BY_TEST = {
    # Lipids
    "CHOLESTEROL, TOTAL": "2093-3",
    "HDL CHOLESTEROL": "2085-9",
    "TRIGLYCERIDES": "2571-8",
    "LDL-CHOLESTEROL": "13457-7",
    "CHOL/HDLC RATIO": "9830-1",
    "NON HDL CHOLESTEROL": "43396-1",
    "APOLIPOPROTEIN B": "1884-6",
    "APOLIPOPROTEIN A1": "1869-7",
    "APOLIPOPROTEIN B/A1 RATIO": "1874-7",
    "LIPOPROTEIN (a)": "43583-4",  # Quest reports nmol/L (moles)
    # Metabolic panel
    "GLUCOSE": "2345-7",
    "UREA NITROGEN (BUN)": "3094-0",
    "CREATININE": "2160-0",
    # CKD-EPI 2021, no race term.
    "EGFR": "98979-8",
    "Est GFR (CKD-EPI 2021)": "98979-8",  # a hospital lab's name for it; the equation is in the name
    # Older Quest reports used CKD-EPI 2009, which gave two race-based
    # results. A different equation, so a different code: don't merge with EGFR.
    "eGFR NON-AFR. AMERICAN": "88294-4",
    "eGFR AFRICAN AMERICAN": "88293-6",
    # Quest's 2006-2007 printouts: the MDRD equation. The report says to multiply
    # it by 1.21 for an African-American patient, MDRD's race factor.
    "GFR ESTIMATED": "33914-3",
    "BUN/CREATININE RATIO": "3097-3",
    "SODIUM": "2951-2",
    "POTASSIUM": "2823-3",
    "CHLORIDE": "2075-0",
    "CARBON DIOXIDE": "2028-9",
    "CALCIUM": "17861-6",
    "PROTEIN, TOTAL": "2885-2",
    "PROTEIN, TOTAL, SERUM": "2885-2",
    "ALBUMIN": "1751-7",
    "GLOBULIN": "10834-0",
    "ALBUMIN/GLOBULIN RATIO": "1759-0",
    "BILIRUBIN, TOTAL": "1975-2",
    "BILIRUBIN, DIRECT": "1968-7",
    "BILIRUBIN, INDIRECT": "1971-1",
    "ALKALINE PHOSPHATASE": "6768-6",
    "AST": "1920-8",
    "ALT": "1742-6",
    "GGT": "2324-2",
    "AMYLASE": "1798-8",
    "LIPASE": "3040-3",
    "URIC ACID": "3084-1",
    # CBC
    "WHITE BLOOD CELL COUNT": "6690-2",
    "RED BLOOD CELL COUNT": "789-8",
    "HEMOGLOBIN": "718-7",
    "HEMATOCRIT": "4544-3",
    "MCV": "787-2",
    "MCH": "785-6",
    "MCHC": "786-4",
    "RDW": "788-0",
    "PLATELET COUNT": "777-3",
    "MPV": "32623-1",
    "ABSOLUTE NEUTROPHILS": "751-8",
    "ABSOLUTE LYMPHOCYTES": "731-0",
    "ABSOLUTE MONOCYTES": "742-7",
    "ABSOLUTE EOSINOPHILS": "711-2",
    "ABSOLUTE BASOPHILS": "704-7",
    "NEUTROPHILS": "770-8",
    "LYMPHOCYTES": "736-9",
    "MONOCYTES": "5905-5",
    "EOSINOPHILS": "713-8",
    "BASOPHILS": "706-2",
    # Iron
    "IRON, TOTAL": "2498-4",
    "IRON BINDING CAPACITY": "2500-7",
    "% SATURATION": "2502-3",
    "FERRITIN": "2276-4",
    # Thyroid
    "TSH": "3016-3",
    "TSH W/REFLEX TO FT4": "3016-3",  # the same TSH measurement; FT4 only runs if TSH is abnormal
    "TSH, 3RD GENERATION": "3016-3",  # Quest's 2010 name for the same TSH assay
    "T4, FREE": "3024-7",
    "Free T4": "3024-7",
    "T3, FREE": "3051-0",
    "Free T3": "3051-0",
    "T4 (THYROXINE), TOTAL": "3026-2",
    "T3 UPTAKE": "3050-2",
    "FREE T4 INDEX (T7)": "32215-6",
    "THYROID PEROXIDASE ANTIBODIES": "8099-4",
    "Thyroid Peroxidase Ab": "8099-4",
    "THYROGLOBULIN ANTIBODIES": "8098-6",
    "Thyroglobulin Antibody": "8098-6",
    "THYROGLOBULIN": "3013-0",  # the protein itself, ng/mL; not the antibody to it
    "CALCITONIN": "1992-7",
    "TSI": "30567-2",  # Quest test code 30551
    "TRAB": "40673-6",  # Quest test code 38683
    # Hormones
    "INSULIN": "20448-7",
    "CORTISOL, TOTAL, LC/MS": "2143-6",
    "DHEA SULFATE": "2191-5",
    "ESTRADIOL": "2243-4",
    "FSH": "15067-2",
    "LH": "10501-5",
    "PROLACTIN": "2842-3",
    "SEX HORMONE BINDING GLOBULIN": "13967-5",
    "TESTOSTERONE, TOTAL, MS": "2986-8",
    "TESTOSTERONE, FREE": "2991-8",
    "LEPTIN": "21365-2",
    # Inflammation, immunology
    "HS CRP": "30522-7",
    "C-REACTIVE PROTEIN": "1988-5",  # the standard assay, mg/dL; not high sensitivity
    "RHEUMATOID FACTOR": "11572-5",
    "ANA SCREEN, IFA": "8061-4",
    "LAMBDA LIGHT CHAIN, FREE, SERUM": "33944-0",
    # Vitamins, metals
    "HEMOGLOBIN A1c": "4548-4",
    "VITAMIN D,25-OH,TOTAL,IA": "62292-8",
    "VITAMIN B12": "2132-9",
    "FOLATE, SERUM": "2284-8",
    "VITAMIN B6, PLASMA": "30552-4",  # pyridoxal 5-phosphate, ng/mL
    "VITAMIN B1 (THIAMINE), SERUM/PLASMA, LC/MS/MS": "20468-5",  # nmol/L
    "HOMOCYSTEINE": "13965-9",
    "METHYLMALONIC ACID": "13964-2",
    "ZINC": "5763-8",
    "CERULOPLASMIN": "2064-4",
    "COPPER - FREE, SERUM/PLASMA": "96257-1",
    "SELENIUM, BLOOD": "5722-4",
    "MERCURY, BLOOD": "5685-3",
    "LEAD (VENOUS)": "77307-7",
    "MAGNESIUM, RBC": "26746-8",
    "MAGNESIUM": "19123-9",  # serum
    "CHOLINESTERASE, SERUM": "2098-2",
    # DIBUCAINE NUMBER has two candidate codes (39354-6, 72569-7), so none.
    # Infection, blood type
    "HEPATITIS A AB, TOTAL": "13951-9",
    "HEPATITIS B SURFACE ANTIGEN": "5196-1",
    "HEPATITIS B SURFACE ANTIBODY QL": "22322-2",
    "HEPATITIS B CORE AB TOTAL": "16933-4",  # core Ab with no Ig class: total
    "HEPATITIS C ANTIBODY": "13955-0",
    "ABO GROUP": "883-9",
    "RH TYPE": "10331-7",
    "PSA, TOTAL": "2857-1",
    "PSA, FREE": "10886-0",
    "PSA, % FREE": "12841-3",
    # Immunoglobulins and celiac antibodies
    "IMMUNOGLOBULIN A": "2458-8",
    "TISSUE TRANSGLUTAMINASE AB, IGA": "31017-7",
    # Urine chemistry outside the urinalysis panel
    "CREATININE, RANDOM URINE": "2161-8",
    "ALBUMIN, URINE": "14957-5",
    # Boston Heart names
    "Total Cholesterol": "2093-3",
    "HDL-C": "2085-9",
    "Triglycerides": "2571-8",
    "Direct LDL-C": "18262-6",  # measured, not calculated like Quest's LDL-CHOLESTEROL
    "Non-HDL-C": "43396-1",
    "TC/HDL-C": "9830-1",
    "VLDL-C": "13458-5",
    "sdLDL-C": "90364-1",
    "ApoB": "1884-6",
    "ApoA-I": "1869-7",
    "ApoB/ApoA-I": "1874-7",
    "Lp(a)": "10835-7",  # Boston Heart reports mg/dL (mass), not Quest's nmol/L
    "LpPLA2 Activity": "86951-1",
    "hs-CRP": "30522-7",
    "Homocysteine": "13965-9",
    "HbA1c": "4548-4",
    "Glucose": "2345-7",
    "BUN": "3094-0",
    "Creatinine": "2160-0",
    "BUN/Creatinine": "3097-3",
    "Sodium": "2951-2",
    "Potassium": "2823-3",
    "Chloride": "2075-0",
    "CO2": "2028-9",
    "Anion Gap": "33037-3",
    "Calcium": "17861-6",
    "Total Protein": "2885-2",
    "Albumin": "1751-7",
    "Total Bilirubin": "1975-2",
    "Alkaline Phosphatase": "6768-6",
    "Uric Acid": "3084-1",
    "Vitamin D, 25-OH": "62292-8",
    "CoQ10": "27923-2",
    # LabCorp names (older scanned reports)
    "WBC": "6690-2",
    "RBC": "789-8",
    "Platelets": "777-3",
    "Lymphs": "736-9",
    "Eos": "713-8",
    "Basos": "706-2",
    "Neutrophils (Absolute)": "751-8",
    "Lymphs (Absolute)": "731-0",
    "Monocytes (Absolute)": "742-7",
    "Eos (Absolute)": "711-2",
    "Baso (Absolute)": "704-7",
    "Immature Granulocytes": "71695-1",
    "Immature Grans (Abs)": "53115-2",
    "Glucose, Serum": "2345-7",
    "Creatinine, Serum": "2160-0",
    "BUN/Creatinine Ratio": "3097-3",
    "Sodium, Serum": "2951-2",
    "Potassium, Serum": "2823-3",
    "Chloride, Serum": "2075-0",
    "Carbon Dioxide, Total": "2028-9",
    "Calcium, Serum": "17861-6",
    "Protein, Total, Serum": "2885-2",
    "Albumin, Serum": "1751-7",
    "Globulin, Total": "10834-0",
    "A/G Ratio": "1759-0",
    "Alkaline Phosphatase, S": "6768-6",
    "AST (SGOT)": "1920-8",
    "ALT (SGPT)": "1742-6",
    "Cholesterol, Total": "2093-3",
    "VLDL Cholesterol Cal": "13458-5",
    "LDL Cholesterol Calc": "13457-7",
    "Prostate Specific Ag, Serum": "2857-1",
    "C-Reactive Protein, Quant": "1988-5",  # mg/L, standard assay
    # Berkeley HeartLab names (scanned reports). Names it shares with Boston
    # Heart or LabCorp (HDL-C, Apo B, Sodium, ...) are found above.
    "LDL-C": "2089-1",  # the method isn't printed, so the code that names none
    "Lp(a), Extended Range": "10835-7",  # mg/dL (mass)
    "CRP (hs)": "30522-7",
    "Urea Nitrogen": "3094-0",
    "Bilirubin; Total": "1975-2",
    "Bilirubin; Direct": "1968-7",
    "Alkaline Phosphotase": "6768-6",  # sic: the report's spelling
    "Phosphorus, inorganic": "2777-1",
}

# Left blank on purpose, because LOINC has no single code we could confirm or
# the code depends on the method: Boston Heart's eGFR (the equation isn't
# printed), HDL subclasses (alpha-1 to alpha-4, pre-beta-1), OxPL-apoB, fatty
# acid indexes and ratios, Quest's ion mobility lipoprotein fractions, the
# hepatitis C antibody index, urine ketones, and Berkeley HeartLab's
# fibrinogen (the method isn't printed), LDL and HDL subclasses (each a share
# of LDL or HDL by gradient gel), their quantitation and the LDL peak size.

# Some names mean a different test depending on the panel: urine vs serum, or
# electrophoresis vs a chemistry analyzer. Keyed by the start of the panel name.
BY_PANEL_AND_TEST = {
    ("URINALYSIS", "GLUCOSE"): "25428-4",
    ("URINALYSIS", "COLOR"): "5778-6",
    ("URINALYSIS", "APPEARANCE"): "5767-9",
    ("URINALYSIS", "SPECIFIC GRAVITY"): "5811-5",
    ("URINALYSIS", "PH"): "5803-2",
    ("URINALYSIS", "BILIRUBIN"): "5770-3",
    ("URINALYSIS", "OCCULT BLOOD"): "5794-3",
    ("URINALYSIS", "PROTEIN"): "20454-5",
    ("URINALYSIS", "NITRITE"): "5802-4",
    ("URINALYSIS", "LEUKOCYTE ESTERASE"): "5799-2",
    ("URINALYSIS", "WBC"): "5821-4",
    ("URINALYSIS", "RBC"): "13945-1",
    ("URINALYSIS", "SQUAMOUS EPITHELIAL CELLS"): "11277-1",
    ("URINALYSIS", "BACTERIA"): "25145-4",
    ("URINALYSIS", "HYALINE CAST"): "5796-8",
    ("PROTEIN ELECTROPHORESIS", "ALBUMIN"): "2862-1",
    ("PROTEIN ELECTROPHORESIS", "ALPHA 1 GLOBULIN"): "2865-4",
    ("PROTEIN ELECTROPHORESIS", "ALPHA 2 GLOBULIN"): "2868-8",
    ("PROTEIN ELECTROPHORESIS", "BETA 1 GLOBULIN"): "32730-4",
    ("PROTEIN ELECTROPHORESIS", "BETA 2 GLOBULIN"): "32731-2",
    ("PROTEIN ELECTROPHORESIS", "GAMMA GLOBULIN"): "2874-6",
}

# Panels whose tests must never fall back to a serum code by name.
OWN_CODES_ONLY = ("URINALYSIS", "PROTEIN ELECTROPHORESIS")


def lookup(test: str, panel: str | None = None) -> str | None:
    if panel:
        for (prefix, name), code in BY_PANEL_AND_TEST.items():
            if name == test and panel.startswith(prefix):
                return code
        if panel.startswith(OWN_CODES_ONLY):
            return None
    return BY_TEST.get(test) or _BY_KEY.get(_key(test))


def _key(name: str) -> str:
    """A name with case and spacing ignored: "Monocytes(Absolute)" finds "Monocytes (Absolute)"."""
    return "".join(name.upper().split())


_BY_KEY = {_key(name): code for name, code in BY_TEST.items()}


def valid_check_digit(code: str) -> bool:
    """True if the code's last digit matches the LOINC mod 10 check digit."""
    num, _, check = code.partition("-")
    if not (num.isdigit() and check.isdigit() and len(check) == 1):
        return False
    total = 0
    for i, ch in enumerate(reversed(num)):
        d = int(ch)
        if i % 2 == 0:
            d *= 2
            d = d // 10 + d % 10
        total += d
    return (10 - total % 10) % 10 == int(check)
