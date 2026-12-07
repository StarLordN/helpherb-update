"""Medical and pharmacy calculators, each with its primary reference.

The language model never does arithmetic itself: it calls these functions as
tools (MedGemma 2 supports native tool calling), and the pharmacist can also
call them directly. Every calculator lists at least one reference; a test
enforces that.

Inputs are checked against plausible ranges so that a unit mix-up (for example
creatinine in umol/L typed into a mg/dL field) fails loudly instead of
returning a wrong number.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass(frozen=True)
class Param:
    name: str
    unit: str
    description: str
    kind: str = "number"            # 'number' | 'integer' | 'boolean' | 'enum'
    minimum: float | None = None
    maximum: float | None = None
    choices: tuple[str, ...] = ()
    default: Any = None

    def schema(self) -> dict:
        d: dict[str, Any] = {"description": f"{self.description} ({self.unit})" if self.unit else self.description}
        if self.kind == "enum":
            d.update(type="string", enum=list(self.choices))
        else:
            d["type"] = self.kind
            if self.minimum is not None:
                d["minimum"] = self.minimum
            if self.maximum is not None:
                d["maximum"] = self.maximum
        return d

    def coerce(self, value: Any) -> Any:
        if value is None:
            if self.default is not None:
                return self.default
            raise ValueError(f"missing input '{self.name}'")
        if self.kind == "boolean":
            if isinstance(value, str):
                v = value.strip().lower()
                if v in ("1", "true", "yes", "y", "ใช่", "มี"):
                    return True
                if v in ("0", "false", "no", "n", "ไม่", "ไม่มี", "ไม่ใช่"):
                    return False
                raise ValueError(f"'{self.name}' must be true/false")
            return bool(value)
        if self.kind == "enum":
            v = str(value).strip().lower()
            if v not in self.choices:
                raise ValueError(f"'{self.name}' must be one of {', '.join(self.choices)}")
            return v
        try:
            x = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"'{self.name}' must be a number") from None
        if not math.isfinite(x):
            raise ValueError(f"'{self.name}' must be finite")
        if self.kind == "integer":
            if x != int(x):
                raise ValueError(f"'{self.name}' must be a whole number")
            x = int(x)
        if self.minimum is not None and x < self.minimum:
            raise ValueError(f"'{self.name}'={x} {self.unit} is below the plausible range (min {self.minimum}); check units")
        if self.maximum is not None and x > self.maximum:
            raise ValueError(f"'{self.name}'={x} {self.unit} is above the plausible range (max {self.maximum}); check units")
        return x


@dataclass(frozen=True)
class Calculator:
    name: str
    title: str
    title_th: str
    params: tuple[Param, ...]
    fn: Callable[..., dict]
    references: tuple[str, ...]
    notes: str = ""

    def run(self, **inputs: Any) -> dict:
        unknown = set(inputs) - {p.name for p in self.params}
        if unknown:
            raise ValueError(f"unknown input(s): {', '.join(sorted(unknown))}")
        args = {p.name: p.coerce(inputs.get(p.name)) for p in self.params}
        out = self.fn(**args)
        return {"calculator": self.name, "title": self.title, "inputs": args, **out,
                "references": list(self.references), "notes": self.notes}

    def tool_schema(self) -> dict:
        required = [p.name for p in self.params if p.default is None]
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": f"{self.title} / {self.title_th}. {self.notes}".strip(),
                "parameters": {
                    "type": "object",
                    "properties": {p.name: p.schema() for p in self.params},
                    "required": required,
                },
            },
        }


REGISTRY: dict[str, Calculator] = {}


def register(calc: Calculator) -> Calculator:
    if calc.name in REGISTRY:
        raise ValueError(f"duplicate calculator {calc.name}")
    if not calc.references:
        raise ValueError(f"calculator {calc.name} has no reference")
    REGISTRY[calc.name] = calc
    return calc


def run(name: str, **inputs: Any) -> dict:
    if name not in REGISTRY:
        raise KeyError(f"unknown calculator '{name}'")
    return REGISTRY[name].run(**inputs)


def r(x: float, nd: int = 1) -> float:
    return round(x + 0.0, nd)


# ---- common parameters ------------------------------------------------------
AGE = Param("age_years", "years", "Age", minimum=18, maximum=120)
AGE_ANY = Param("age_years", "years", "Age", minimum=0, maximum=120)
SEX = Param("sex", "", "Sex", kind="enum", choices=("male", "female"))
WT = Param("weight_kg", "kg", "Body weight", minimum=0.3, maximum=400)
HT = Param("height_cm", "cm", "Height", minimum=30, maximum=250)
SCR = Param("scr_mg_dl", "mg/dL", "Serum creatinine (divide umol/L by 88.4)", minimum=0.1, maximum=25)

# ---- body size ----------------------------------------------------------------


def _bmi(weight_kg: float, height_cm: float) -> dict:
    bmi = weight_kg / (height_cm / 100) ** 2
    if bmi < 18.5:
        who, asia = "underweight", "underweight"
    elif bmi < 25:
        who = "normal"
        asia = "normal" if bmi < 23 else "overweight (at risk)"
    elif bmi < 30:
        who, asia = "pre-obese", "obese class I"
    else:
        who, asia = "obese", "obese class II"
    return {"value": r(bmi, 1), "unit": "kg/m2", "class_who": who, "class_asia_pacific": asia}


register(Calculator(
    "bmi", "Body mass index", "ดัชนีมวลกาย", (WT, HT), _bmi,
    ("WHO. Obesity: preventing and managing the global epidemic. WHO Technical Report Series 894. Geneva: WHO; 2000.",
     "WHO/IASO/IOTF. The Asia-Pacific perspective: redefining obesity and its treatment. Sydney: Health Communications Australia; 2000."),
    "Asia-Pacific cut-offs: 23 overweight, 25 obese I, 30 obese II.",
))


def _bsa_mosteller(weight_kg: float, height_cm: float) -> dict:
    return {"value": r(math.sqrt(height_cm * weight_kg / 3600), 2), "unit": "m2"}


register(Calculator(
    "bsa_mosteller", "Body surface area (Mosteller)", "พื้นที่ผิวกาย (Mosteller)", (WT, HT), _bsa_mosteller,
    ("Mosteller RD. Simplified calculation of body-surface area. N Engl J Med. 1987;317(17):1098.",),
))


def _bsa_dubois(weight_kg: float, height_cm: float) -> dict:
    return {"value": r(0.007184 * weight_kg ** 0.425 * height_cm ** 0.725, 2), "unit": "m2"}


register(Calculator(
    "bsa_dubois", "Body surface area (Du Bois)", "พื้นที่ผิวกาย (Du Bois)", (WT, HT), _bsa_dubois,
    ("Du Bois D, Du Bois EF. A formula to estimate the approximate surface area if height and weight be known. "
     "Arch Intern Med. 1916;17(6):863-871.",),
))


def _ibw(sex: str, height_cm: float) -> float:
    inches_over_5ft = height_cm / 2.54 - 60
    return (50.0 if sex == "male" else 45.5) + 2.3 * inches_over_5ft


def _ibw_devine(sex: str, height_cm: float) -> dict:
    if height_cm < 152.4:
        raise ValueError("Devine formula is defined for height >= 152.4 cm (5 ft)")
    return {"value": r(_ibw(sex, height_cm), 1), "unit": "kg"}


register(Calculator(
    "ibw_devine", "Ideal body weight (Devine)", "น้ำหนักตัวในอุดมคติ (Devine)",
    (SEX, Param("height_cm", "cm", "Height", minimum=152.4, maximum=250)), _ibw_devine,
    ("Devine BJ. Gentamicin therapy. Drug Intell Clin Pharm. 1974;8:650-655.",),
))


def _adjbw(sex: str, height_cm: float, weight_kg: float) -> dict:
    ibw = _ibw(sex, height_cm)
    adj = ibw + 0.4 * (weight_kg - ibw) if weight_kg > ibw else weight_kg
    return {"value": r(adj, 1), "unit": "kg", "ibw_kg": r(ibw, 1),
            "percent_of_ibw": r(100 * weight_kg / ibw, 0)}


register(Calculator(
    "adjusted_body_weight", "Adjusted body weight (IBW + 0.4 x excess)", "น้ำหนักปรับ (Adjusted BW)",
    (SEX, Param("height_cm", "cm", "Height", minimum=152.4, maximum=250), WT), _adjbw,
    ("Devine BJ. Gentamicin therapy. Drug Intell Clin Pharm. 1974;8:650-655.",
     "Bauer LA. Applied Clinical Pharmacokinetics. 3rd ed. New York: McGraw-Hill Education; 2014 (dosing weight in obesity)."),
    "If actual weight is not above IBW, actual weight is returned.",
))

# ---- kidney -------------------------------------------------------------------


def _crcl(age_years: float, weight_kg: float, scr_mg_dl: float, sex: str) -> dict:
    v = (140 - age_years) * weight_kg / (72 * scr_mg_dl)
    if sex == "female":
        v *= 0.85
    return {"value": r(v, 1), "unit": "mL/min"}


register(Calculator(
    "crcl_cockcroft_gault", "Creatinine clearance (Cockcroft-Gault)", "ค่าการกำจัดครีเอตินีน (Cockcroft-Gault)",
    (AGE, WT, SCR, SEX), _crcl,
    ("Cockcroft DW, Gault MH. Prediction of creatinine clearance from serum creatinine. Nephron. 1976;16(1):31-41.",),
    "Which weight to use (actual, ideal or adjusted) depends on the drug label or local protocol.",
))


def _ckd_epi_2021(age_years: float, scr_mg_dl: float, sex: str) -> dict:
    k, a = (0.7, -0.241) if sex == "female" else (0.9, -0.302)
    x = scr_mg_dl / k
    v = 142 * min(x, 1) ** a * max(x, 1) ** -1.200 * 0.9938 ** age_years
    if sex == "female":
        v *= 1.012
    if v >= 90:
        stage = "G1"
    elif v >= 60:
        stage = "G2"
    elif v >= 45:
        stage = "G3a"
    elif v >= 30:
        stage = "G3b"
    elif v >= 15:
        stage = "G4"
    else:
        stage = "G5"
    return {"value": r(v, 0), "unit": "mL/min/1.73m2", "kdigo_gfr_category": stage}


register(Calculator(
    "egfr_ckd_epi_2021", "eGFR, CKD-EPI 2021 creatinine (race-free)", "eGFR (CKD-EPI 2021)",
    (AGE, SCR, SEX), _ckd_epi_2021,
    ("Inker LA, Eneanya ND, Coresh J, et al. New creatinine- and cystatin C-based equations to estimate GFR without race. "
     "N Engl J Med. 2021;385(19):1737-1749.",
     "KDIGO 2012 Clinical Practice Guideline for the Evaluation and Management of CKD. Kidney Int Suppl. 2013;3(1):1-150."),
))

# ---- electrolytes / chemistry ----------------------------------------------------
NA = Param("sodium_mmol_l", "mmol/L", "Serum sodium", minimum=90, maximum=200)
CL = Param("chloride_mmol_l", "mmol/L", "Serum chloride", minimum=50, maximum=150)
HCO3 = Param("bicarbonate_mmol_l", "mmol/L", "Serum bicarbonate", minimum=1, maximum=60)
ALB = Param("albumin_g_dl", "g/dL", "Serum albumin", minimum=0.5, maximum=7)
GLU = Param("glucose_mg_dl", "mg/dL", "Plasma glucose (mmol/L x 18)", minimum=10, maximum=3000)


def _anion_gap(sodium_mmol_l: float, chloride_mmol_l: float, bicarbonate_mmol_l: float,
               albumin_g_dl: float = -1.0) -> dict:
    ag = sodium_mmol_l - (chloride_mmol_l + bicarbonate_mmol_l)
    out = {"value": r(ag, 1), "unit": "mmol/L"}
    if albumin_g_dl > 0:
        out["albumin_corrected"] = r(ag + 2.5 * (4.0 - albumin_g_dl), 1)
    return out


register(Calculator(
    "anion_gap", "Anion gap (optional albumin correction)", "แอนไอออนแก็ป",
    (NA, CL, HCO3, Param("albumin_g_dl", "g/dL", "Serum albumin, optional", minimum=-1, maximum=7, default=-1.0)),
    _anion_gap,
    ("Emmett M, Narins RG. Clinical use of the anion gap. Medicine (Baltimore). 1977;56(1):38-54.",
     "Figge J, Jabor A, Kazda A, Fencl V. Anion gap and hypoalbuminemia. Crit Care Med. 1998;26(11):1807-1810."),
    "Albumin correction: AG + 2.5 x (4.0 - albumin g/dL).",
))


def _corrected_calcium(calcium_mg_dl: float, albumin_g_dl: float) -> dict:
    return {"value": r(calcium_mg_dl + 0.8 * (4.0 - albumin_g_dl), 2), "unit": "mg/dL"}


register(Calculator(
    "corrected_calcium", "Albumin-corrected calcium", "แคลเซียมแก้ตามอัลบูมิน",
    (Param("calcium_mg_dl", "mg/dL", "Total serum calcium (mmol/L x 4.008)", minimum=2, maximum=20), ALB),
    _corrected_calcium,
    ("Payne RB, Little AJ, Williams RB, Milner JR. Interpretation of serum calcium in patients with abnormal serum proteins. "
     "Br Med J. 1973;4(5893):643-646.",),
))


def _corrected_sodium(sodium_mmol_l: float, glucose_mg_dl: float, factor: str) -> dict:
    f = 1.6 if factor == "katz" else 2.4
    v = sodium_mmol_l + f * max(glucose_mg_dl - 100, 0) / 100
    return {"value": r(v, 1), "unit": "mmol/L", "factor_per_100mg_dl": f}


register(Calculator(
    "corrected_sodium_hyperglycemia", "Sodium corrected for hyperglycaemia", "โซเดียมแก้ตามระดับน้ำตาล",
    (NA, GLU, Param("factor", "", "Correction factor", kind="enum", choices=("katz", "hillier"), default="hillier")),
    _corrected_sodium,
    ("Katz MA. Hyperglycemia-induced hyponatremia: calculation of expected serum sodium depression. "
     "N Engl J Med. 1973;289(16):843-844.",
     "Hillier TA, Abbott RD, Barrett EJ. Hyponatremia: evaluating the correction factor for hyperglycemia. "
     "Am J Med. 1999;106(4):399-403."),
    "Katz 1.6, Hillier 2.4 mmol/L per 100 mg/dL glucose above 100.",
))


def _osm(sodium_mmol_l: float, glucose_mg_dl: float, bun_mg_dl: float, measured_mosm_kg: float = -1.0) -> dict:
    calc = 2 * sodium_mmol_l + glucose_mg_dl / 18 + bun_mg_dl / 2.8
    out = {"value": r(calc, 0), "unit": "mOsm/kg"}
    if measured_mosm_kg > 0:
        out["osmolal_gap"] = r(measured_mosm_kg - calc, 0)
    return out


register(Calculator(
    "serum_osmolality", "Calculated serum osmolality (and osmolal gap)", "ออสโมลาลิตีคำนวณ",
    (NA, GLU, Param("bun_mg_dl", "mg/dL", "Blood urea nitrogen", minimum=1, maximum=300),
     Param("measured_mosm_kg", "mOsm/kg", "Measured osmolality, optional", minimum=-1, maximum=500, default=-1.0)),
    _osm,
    ("Dorwart WV, Chalmers L. Comparison of methods for calculating serum osmolality from chemical concentrations, "
     "and the prognostic value of such calculations. Clin Chem. 1975;21(2):190-194.",),
    "2 x Na + glucose/18 + BUN/2.8.",
))


def _free_water(sodium_mmol_l: float, weight_kg: float, tbw_fraction: float) -> dict:
    if sodium_mmol_l <= 140:
        raise ValueError("free water deficit applies only to hypernatraemia (Na > 140)")
    tbw = tbw_fraction * weight_kg
    return {"value": r(tbw * (sodium_mmol_l / 140 - 1), 1), "unit": "L", "total_body_water_l": r(tbw, 1)}


register(Calculator(
    "free_water_deficit", "Free water deficit", "ปริมาณน้ำที่ขาด (ภาวะโซเดียมสูง)",
    (NA, WT, Param("tbw_fraction", "", "Total body water fraction: 0.6 adult man, 0.5 adult woman or older man, "
                   "0.45 older woman", minimum=0.4, maximum=0.8)),
    _free_water,
    ("Adrogué HJ, Madias NE. Hypernatremia. N Engl J Med. 2000;342(20):1493-1499.",),
))

# ---- cardiology --------------------------------------------------------------------
QT = Param("qt_ms", "ms", "Measured QT interval", minimum=200, maximum=800)
HR = Param("heart_rate_bpm", "beats/min", "Heart rate", minimum=20, maximum=250)


def _qtc_bazett(qt_ms: float, heart_rate_bpm: float) -> dict:
    rr = 60 / heart_rate_bpm
    return {"value": r(qt_ms / math.sqrt(rr), 0), "unit": "ms", "rr_s": r(rr, 3)}


def _qtc_fridericia(qt_ms: float, heart_rate_bpm: float) -> dict:
    rr = 60 / heart_rate_bpm
    return {"value": r(qt_ms / rr ** (1 / 3), 0), "unit": "ms", "rr_s": r(rr, 3)}


register(Calculator(
    "qtc_bazett", "Corrected QT (Bazett)", "QTc (Bazett)", (QT, HR), _qtc_bazett,
    ("Bazett HC. An analysis of the time-relations of electrocardiograms. Heart. 1920;7:353-370.",),
    "Bazett over-corrects at high heart rates; Fridericia is often preferred for drug QT monitoring.",
))
register(Calculator(
    "qtc_fridericia", "Corrected QT (Fridericia)", "QTc (Fridericia)", (QT, HR), _qtc_fridericia,
    ("Fridericia LS. Die Systolendauer im Elektrokardiogramm bei normalen Menschen und bei Herzkranken. "
     "Acta Med Scand. 1920;53:469-486.",),
))


def _map(sbp_mmhg: float, dbp_mmhg: float) -> dict:
    if dbp_mmhg >= sbp_mmhg:
        raise ValueError("diastolic must be lower than systolic")
    return {"value": r((sbp_mmhg + 2 * dbp_mmhg) / 3, 0), "unit": "mmHg"}


register(Calculator(
    "mean_arterial_pressure", "Mean arterial pressure", "ความดันเลือดแดงเฉลี่ย",
    (Param("sbp_mmhg", "mmHg", "Systolic BP", minimum=40, maximum=300),
     Param("dbp_mmhg", "mmHg", "Diastolic BP", minimum=20, maximum=200)), _map,
    ("Klabunde RE. Cardiovascular Physiology Concepts. 2nd ed. Philadelphia: Lippincott Williams & Wilkins; 2011 "
     "(MAP ~ DBP + 1/3 pulse pressure at resting heart rate).",),
))


def _b(name: str, desc: str) -> Param:
    return Param(name, "", desc, kind="boolean")


def _cha2ds2_vasc(age_years: float, sex: str, chf: bool, hypertension: bool, diabetes: bool,
                  stroke_tia_thromboembolism: bool, vascular_disease: bool) -> dict:
    s = 0
    s += 2 if age_years >= 75 else (1 if age_years >= 65 else 0)
    s += 1 if sex == "female" else 0
    s += int(chf) + int(hypertension) + int(diabetes) + int(vascular_disease)
    s += 2 if stroke_tia_thromboembolism else 0
    return {"value": s, "unit": "points (0-9)"}


register(Calculator(
    "cha2ds2_vasc", "CHA2DS2-VASc stroke risk in atrial fibrillation", "คะแนน CHA2DS2-VASc",
    (AGE, SEX, _b("chf", "Congestive heart failure / LV dysfunction"), _b("hypertension", "Hypertension"),
     _b("diabetes", "Diabetes mellitus"), _b("stroke_tia_thromboembolism", "Prior stroke, TIA or thromboembolism"),
     _b("vascular_disease", "Vascular disease (prior MI, PAD, aortic plaque)")),
    _cha2ds2_vasc,
    ("Lip GYH, Nieuwlaat R, Pisters R, Lane DA, Crijns HJGM. Refining clinical risk stratification for predicting stroke "
     "and thromboembolism in atrial fibrillation using a novel risk factor-based approach: the Euro Heart Survey on "
     "atrial fibrillation. Chest. 2010;137(2):263-272.",),
))


def _has_bled(hypertension_uncontrolled: bool, abnormal_renal: bool, abnormal_liver: bool, stroke: bool,
              bleeding: bool, labile_inr: bool, age_over_65: bool, drugs_antiplatelet_nsaid: bool,
              alcohol: bool) -> dict:
    s = sum(map(int, (hypertension_uncontrolled, abnormal_renal, abnormal_liver, stroke, bleeding, labile_inr,
                      age_over_65, drugs_antiplatelet_nsaid, alcohol)))
    return {"value": s, "unit": "points (0-9)", "high_risk": s >= 3}


register(Calculator(
    "has_bled", "HAS-BLED bleeding risk on anticoagulation", "คะแนน HAS-BLED",
    (_b("hypertension_uncontrolled", "Uncontrolled hypertension, SBP > 160 mmHg"),
     _b("abnormal_renal", "Dialysis, transplant, Cr >= 2.26 mg/dL"),
     _b("abnormal_liver", "Cirrhosis or bilirubin > 2x ULN with AST/ALT > 3x ULN"),
     _b("stroke", "Prior stroke"), _b("bleeding", "Prior major bleeding or predisposition"),
     _b("labile_inr", "Labile INR (TTR < 60%)"), _b("age_over_65", "Age > 65"),
     _b("drugs_antiplatelet_nsaid", "Antiplatelet or NSAID use"), _b("alcohol", ">= 8 drinks/week")),
    _has_bled,
    ("Pisters R, Lane DA, Nieuwlaat R, de Vos CB, Crijns HJGM, Lip GYH. A novel user-friendly score (HAS-BLED) to assess "
     "1-year risk of major bleeding in patients with atrial fibrillation: the Euro Heart Survey. "
     "Chest. 2010;138(5):1093-1100.",),
    "Score >= 3 indicates high risk: address modifiable factors; not by itself a reason to withhold anticoagulation.",
))

# ---- liver ----------------------------------------------------------------------------
BILI = Param("bilirubin_mg_dl", "mg/dL", "Total bilirubin (umol/L / 17.1)", minimum=0.1, maximum=80)
INR = Param("inr", "", "INR", minimum=0.5, maximum=15)


def _child_pugh(bilirubin_mg_dl: float, albumin_g_dl: float, inr: float, ascites: str,
                encephalopathy: str) -> dict:
    s = 1 if bilirubin_mg_dl < 2 else (2 if bilirubin_mg_dl <= 3 else 3)
    s += 1 if albumin_g_dl > 3.5 else (2 if albumin_g_dl >= 2.8 else 3)
    s += 1 if inr < 1.7 else (2 if inr <= 2.3 else 3)
    s += {"none": 1, "mild": 2, "moderate_severe": 3}[ascites]
    s += {"none": 1, "grade1_2": 2, "grade3_4": 3}[encephalopathy]
    cls = "A" if s <= 6 else ("B" if s <= 9 else "C")
    return {"value": s, "unit": "points (5-15)", "class": cls}


register(Calculator(
    "child_pugh", "Child-Pugh score", "คะแนน Child-Pugh",
    (BILI, ALB, INR,
     Param("ascites", "", "Ascites", kind="enum", choices=("none", "mild", "moderate_severe")),
     Param("encephalopathy", "", "Hepatic encephalopathy", kind="enum", choices=("none", "grade1_2", "grade3_4"))),
    _child_pugh,
    ("Pugh RNH, Murray-Lyon IM, Dawson JL, Pietroni MC, Williams R. Transection of the oesophagus for bleeding "
     "oesophageal varices. Br J Surg. 1973;60(8):646-649.",),
    "Class A 5-6, B 7-9, C 10-15. Many drug labels give hepatic dose adjustments by Child-Pugh class.",
))


def _meld(bilirubin_mg_dl: float, inr: float, scr_mg_dl: float, dialysis_twice_past_week: bool,
          sodium_mmol_l: float = -1.0) -> dict:
    cr = 4.0 if dialysis_twice_past_week else min(max(scr_mg_dl, 1.0), 4.0)
    b, i = max(bilirubin_mg_dl, 1.0), max(inr, 1.0)
    raw = 3.78 * math.log(b) + 11.2 * math.log(i) + 9.57 * math.log(cr) + 6.43
    # OPTN: MELD(i) = (0.957 ln Cr + 0.378 ln bili + 1.120 ln INR + 0.643) rounded to tenths, x 10
    meld_i = min(math.floor(raw + 0.5), 40)
    out = {"value": meld_i, "unit": "points (6-40)", "meld_unrounded": r(raw, 2)}
    if sodium_mmol_l > 0:
        na = min(max(sodium_mmol_l, 125), 137)
        if meld_i > 11:
            v = meld_i + 1.32 * (137 - na) - 0.033 * meld_i * (137 - na)
            out["meld_na"] = min(math.floor(v + 0.5), 40)
        else:
            out["meld_na"] = meld_i
    return out


register(Calculator(
    "meld", "MELD (UNOS) and optional MELD-Na", "คะแนน MELD",
    (BILI, INR, SCR, _b("dialysis_twice_past_week", "Dialysis >= 2 times or CVVHD 24 h in past week"),
     Param("sodium_mmol_l", "mmol/L", "Serum sodium for MELD-Na, optional", minimum=-1, maximum=200, default=-1.0)),
    _meld,
    ("Kamath PS, Wiesner RH, Malinchoc M, et al. A model to predict survival in patients with end-stage liver disease. "
     "Hepatology. 2001;33(2):464-470.",
     "Kim WR, Biggins SW, Kremers WK, et al. Hyponatremia and mortality among patients on the liver-transplant waiting "
     "list. N Engl J Med. 2008;359(10):1018-1026.",
     "OPTN Policy 9.1 MELD score, serum sodium added January 2016: "
     "https://optn.transplant.hrsa.gov/news/meld-serum-sodium-policy-changes"),
    "OPTN rules: values below 1.0 set to 1.0; creatinine capped at 4.0 (4.0 if dialysed); sodium bounded 125-137; "
    "sodium term only when MELD > 11; maximum 40.",
))

# ---- dosing and pharmacy compounding --------------------------------------------------


def _weight_dose(weight_kg: float, dose_mg_per_kg: float, max_dose_mg: float, doses_per_day: int) -> dict:
    single = weight_kg * dose_mg_per_kg
    capped = max_dose_mg > 0 and single > max_dose_mg
    if capped:
        single = max_dose_mg
    return {"value": r(single, 2), "unit": "mg per dose", "capped_at_max": capped,
            "daily_mg": r(single * doses_per_day, 2)}


register(Calculator(
    "weight_based_dose", "Weight-based dose (mg/kg) with maximum cap", "ขนาดยาตามน้ำหนักตัว",
    (WT, Param("dose_mg_per_kg", "mg/kg", "Dose per kg per dose, from the drug's label/reference", minimum=0.0001,
               maximum=1000),
     Param("max_dose_mg", "mg", "Maximum single dose from the label (0 = none)", minimum=0, maximum=100000, default=0.0),
     Param("doses_per_day", "", "Doses per day", kind="integer", minimum=1, maximum=24, default=1)),
    _weight_dose,
    ("The mg/kg dose and maximum must come from the drug's own label or a pediatric dosing reference; "
     "this tool only does the arithmetic (dose = weight x mg/kg, capped at the maximum).",),
))


def _volume_for_dose(dose_mg: float, concentration_mg: float, per_volume_ml: float) -> dict:
    return {"value": r(dose_mg * per_volume_ml / concentration_mg, 2), "unit": "mL"}


register(Calculator(
    "volume_for_dose", "Volume of liquid for a dose", "ปริมาตรยาน้ำที่ต้องให้",
    (Param("dose_mg", "mg", "Dose wanted", minimum=0.0001, maximum=100000),
     Param("concentration_mg", "mg", "Strength: mg in ...", minimum=0.0001, maximum=100000),
     Param("per_volume_ml", "mL", "... this many mL (e.g. 120 mg / 5 mL)", minimum=0.01, maximum=10000)),
    _volume_for_dose,
    ("Stockton SJ. Ansel's Pharmaceutical Calculations. Philadelphia: Wolters Kluwer (dose = strength x volume).",),
))


def _infusion_rate(dose_mcg_kg_min: float, weight_kg: float, drug_mg: float, bag_volume_ml: float) -> dict:
    conc_mcg_ml = drug_mg * 1000 / bag_volume_ml
    rate = dose_mcg_kg_min * weight_kg * 60 / conc_mcg_ml
    return {"value": r(rate, 1), "unit": "mL/h", "concentration_mcg_ml": r(conc_mcg_ml, 1)}


register(Calculator(
    "infusion_rate", "IV infusion rate from mcg/kg/min", "อัตราหยดยา (mL/h) จาก mcg/kg/min",
    (Param("dose_mcg_kg_min", "mcg/kg/min", "Ordered dose", minimum=0.001, maximum=1000), WT,
     Param("drug_mg", "mg", "Drug amount in the bag", minimum=0.001, maximum=100000),
     Param("bag_volume_ml", "mL", "Final volume of the bag", minimum=1, maximum=5000)),
    _infusion_rate,
    ("Stockton SJ. Ansel's Pharmaceutical Calculations. Philadelphia: Wolters Kluwer (intravenous infusion rate "
     "calculations).",),
))


def _drip_rate(volume_ml: float, time_min: float, drop_factor_gtt_ml: float) -> dict:
    return {"value": r(volume_ml * drop_factor_gtt_ml / time_min, 0), "unit": "drops/min",
            "ml_per_hour": r(volume_ml / time_min * 60, 1)}


register(Calculator(
    "drip_rate", "Gravity drip rate", "อัตราหยด (หยด/นาที)",
    (Param("volume_ml", "mL", "Volume to infuse", minimum=1, maximum=10000),
     Param("time_min", "min", "Infusion time", minimum=1, maximum=10000),
     Param("drop_factor_gtt_ml", "drops/mL", "Set drop factor (e.g. 10, 15, 20, 60)", minimum=5, maximum=60)),
    _drip_rate,
    ("Stockton SJ. Ansel's Pharmaceutical Calculations. Philadelphia: Wolters Kluwer (drops/min = mL x drop factor / min).",),
))


def _dilution(c1: float, c2: float, v2_ml: float) -> dict:
    if c2 >= c1:
        raise ValueError("final concentration must be lower than stock concentration")
    v1 = c2 * v2_ml / c1
    return {"value": r(v1, 2), "unit": "mL of stock", "diluent_ml": r(v2_ml - v1, 2)}


register(Calculator(
    "dilution_c1v1", "Dilution C1V1 = C2V2", "การเจือจาง C1V1 = C2V2",
    (Param("c1", "same unit as c2", "Stock concentration", minimum=1e-9, maximum=1e9),
     Param("c2", "same unit as c1", "Final concentration", minimum=1e-9, maximum=1e9),
     Param("v2_ml", "mL", "Final volume", minimum=0.01, maximum=1e6)),
    _dilution,
    ("Stockton SJ. Ansel's Pharmaceutical Calculations. Philadelphia: Wolters Kluwer (dilution and concentration).",),
))


def _alligation(high_percent: float, low_percent: float, target_percent: float, total_amount: float) -> dict:
    if not low_percent < target_percent < high_percent:
        raise ValueError("target strength must lie strictly between the low and high strengths")
    parts_high = target_percent - low_percent
    parts_low = high_percent - target_percent
    total_parts = parts_high + parts_low
    return {"value": r(total_amount * parts_high / total_parts, 2), "unit": "amount of high strength",
            "low_strength_amount": r(total_amount * parts_low / total_parts, 2),
            "ratio_high_to_low": f"{r(parts_high, 4)}:{r(parts_low, 4)}"}


register(Calculator(
    "alligation", "Alligation (mix two strengths to a target)", "การผสมยาสองความแรง (Alligation)",
    (Param("high_percent", "%", "Higher strength", minimum=0, maximum=100),
     Param("low_percent", "%", "Lower strength (0 for diluent/base)", minimum=0, maximum=100),
     Param("target_percent", "%", "Wanted strength", minimum=0, maximum=100),
     Param("total_amount", "g or mL", "Total amount to make", minimum=0.001, maximum=1e6)),
    _alligation,
    ("Stockton SJ. Ansel's Pharmaceutical Calculations. Philadelphia: Wolters Kluwer (alligation medial and alternate).",),
))

# ---- unit conversion ----------------------------------------------------------------------
CONVERSIONS = {
    # name: (factor to multiply, from unit, to unit, reference)
    "creatinine_umol_to_mg_dl": (1 / 88.4, "umol/L", "mg/dL"),
    "creatinine_mg_dl_to_umol": (88.4, "mg/dL", "umol/L"),
    "glucose_mmol_to_mg_dl": (18.016, "mmol/L", "mg/dL"),
    "glucose_mg_dl_to_mmol": (1 / 18.016, "mg/dL", "mmol/L"),
    "bilirubin_umol_to_mg_dl": (1 / 17.1, "umol/L", "mg/dL"),
    "calcium_mmol_to_mg_dl": (4.008, "mmol/L", "mg/dL"),
    "lb_to_kg": (0.45359237, "lb", "kg"),
    "inch_to_cm": (2.54, "inch", "cm"),
}


def _convert(conversion: str, value: float) -> dict:
    f, a, b = CONVERSIONS[conversion]
    return {"value": r(value * f, 3), "unit": b, "from_unit": a}


register(Calculator(
    "convert_units", "Laboratory / body unit conversion", "แปลงหน่วย",
    (Param("conversion", "", "Which conversion", kind="enum", choices=tuple(CONVERSIONS)),
     Param("value", "", "Value to convert", minimum=0, maximum=1e6)),
    _convert,
    ("Factors follow from molar masses: creatinine 113.12, glucose 180.16, bilirubin 584.66, calcium 40.078 g/mol. "
     "See SI conversion tables in: Iverson C, et al. AMA Manual of Style. 10th ed. New York: Oxford University Press; 2007.",),
))


def tool_schemas() -> list[dict]:
    return [c.tool_schema() for c in REGISTRY.values()]


def catalogue() -> list[dict]:
    return [
        {"name": c.name, "title": c.title, "title_th": c.title_th, "notes": c.notes,
         "references": list(c.references),
         "params": [{"name": p.name, "unit": p.unit, "description": p.description, "kind": p.kind,
                     "choices": list(p.choices), "default": p.default, "minimum": p.minimum,
                     "maximum": p.maximum} for p in c.params]}
        for c in REGISTRY.values()
    ]
