"""Expected values are worked by hand from each formula's primary reference."""

import math

import pytest

from pharmarag import calculators as C


def v(name, **kw):
    return C.run(name, **kw)


def test_every_calculator_has_a_reference_and_valid_tool_schema():
    assert len(C.REGISTRY) >= 25
    for c in C.REGISTRY.values():
        assert c.references and all(len(r) > 20 for r in c.references), c.name
        sch = c.tool_schema()["function"]
        assert sch["name"] == c.name
        props = sch["parameters"]["properties"]
        assert set(sch["parameters"]["required"]) <= set(props)


@pytest.mark.parametrize("w,h,val,who,asia", [
    (70, 175, 22.9, "normal", "normal"),
    (80, 170, 27.7, "pre-obese", "obese class I"),
    (68, 170, 23.5, "normal", "overweight (at risk)"),
])
def test_bmi(w, h, val, who, asia):
    out = v("bmi", weight_kg=w, height_cm=h)
    assert (out["value"], out["class_who"], out["class_asia_pacific"]) == (val, who, asia)


def test_bsa():
    assert v("bsa_mosteller", weight_kg=80, height_cm=180)["value"] == 2.0  # sqrt(180*80/3600) = 2
    assert v("bsa_dubois", weight_kg=70, height_cm=175)["value"] == 1.85


def test_ibw_and_adjusted_weight():
    six_ft, five_ft_four = 6 * 12 * 2.54, 64 * 2.54
    assert v("ibw_devine", sex="male", height_cm=six_ft)["value"] == 77.6       # 50 + 2.3*12
    assert v("ibw_devine", sex="female", height_cm=five_ft_four)["value"] == 54.7  # 45.5 + 2.3*4
    adj = v("adjusted_body_weight", sex="male", height_cm=six_ft, weight_kg=120)
    assert adj["value"] == 94.6 and adj["ibw_kg"] == 77.6                         # 77.6 + 0.4*42.4
    assert v("adjusted_body_weight", sex="male", height_cm=six_ft, weight_kg=60)["value"] == 60


def test_cockcroft_gault():
    assert v("crcl_cockcroft_gault", age_years=60, weight_kg=72, scr_mg_dl=1.0, sex="male")["value"] == 80.0
    assert v("crcl_cockcroft_gault", age_years=60, weight_kg=72, scr_mg_dl=1.0, sex="female")["value"] == 68.0


def test_ckd_epi_2021():
    # At Scr == kappa both min/max terms are 1, leaving 142 * 0.9938**age (* 1.012 if female)
    m = v("egfr_ckd_epi_2021", age_years=40, scr_mg_dl=0.9, sex="male")
    f = v("egfr_ckd_epi_2021", age_years=40, scr_mg_dl=0.7, sex="female")
    assert m["value"] == round(142 * 0.9938 ** 40) == 111
    assert f["value"] == round(142 * 0.9938 ** 40 * 1.012) == 112
    # Female 50 y, Scr 1.0: 142 * (1.0/0.7)**-1.2 * 0.9938**50 * 1.012 = 68.6
    out = v("egfr_ckd_epi_2021", age_years=50, scr_mg_dl=1.0, sex="female")
    assert out["value"] == 69 and out["kdigo_gfr_category"] == "G2"
    # male 70 y: Scr 4.0 -> 15.3 (G4); Scr 5.0 -> 11.7 (G5)
    assert v("egfr_ckd_epi_2021", age_years=70, scr_mg_dl=4.0, sex="male")["kdigo_gfr_category"] == "G4"
    assert v("egfr_ckd_epi_2021", age_years=70, scr_mg_dl=5.0, sex="male")["value"] == 12


def test_chemistry():
    ag = v("anion_gap", sodium_mmol_l=140, chloride_mmol_l=104, bicarbonate_mmol_l=24, albumin_g_dl=2.0)
    assert ag["value"] == 12 and ag["albumin_corrected"] == 17
    assert "albumin_corrected" not in v("anion_gap", sodium_mmol_l=140, chloride_mmol_l=104, bicarbonate_mmol_l=24)
    assert v("corrected_calcium", calcium_mg_dl=8.0, albumin_g_dl=2.0)["value"] == 9.6
    assert v("corrected_sodium_hyperglycemia", sodium_mmol_l=130, glucose_mg_dl=600)["value"] == 142.0
    assert v("corrected_sodium_hyperglycemia", sodium_mmol_l=130, glucose_mg_dl=600, factor="katz")["value"] == 138.0
    osm = v("serum_osmolality", sodium_mmol_l=140, glucose_mg_dl=180, bun_mg_dl=28, measured_mosm_kg=320)
    assert osm["value"] == 300 and osm["osmolal_gap"] == 20
    assert v("free_water_deficit", sodium_mmol_l=160, weight_kg=70, tbw_fraction=0.6)["value"] == 6.0
    with pytest.raises(ValueError):
        v("free_water_deficit", sodium_mmol_l=135, weight_kg=70, tbw_fraction=0.6)


def test_cardiology():
    assert v("qtc_bazett", qt_ms=400, heart_rate_bpm=60)["value"] == 400
    assert v("qtc_bazett", qt_ms=400, heart_rate_bpm=100)["value"] == 516
    assert v("qtc_fridericia", qt_ms=400, heart_rate_bpm=100)["value"] == 474
    assert v("mean_arterial_pressure", sbp_mmhg=120, dbp_mmhg=80)["value"] == 93
    base = dict(chf=False, hypertension=True, diabetes=True, stroke_tia_thromboembolism=False, vascular_disease=False)
    assert v("cha2ds2_vasc", age_years=76, sex="female", **base)["value"] == 5
    assert v("cha2ds2_vasc", age_years=70, sex="male", **base)["value"] == 3
    allp = dict(chf=True, hypertension=True, diabetes=True, stroke_tia_thromboembolism=True, vascular_disease=True)
    assert v("cha2ds2_vasc", age_years=80, sex="female", **allp)["value"] == 9
    keys = ["hypertension_uncontrolled", "abnormal_renal", "abnormal_liver", "stroke", "bleeding", "labile_inr",
            "age_over_65", "drugs_antiplatelet_nsaid", "alcohol"]
    assert v("has_bled", **{k: True for k in keys})["value"] == 9
    three = v("has_bled", **{k: (i < 3) for i, k in enumerate(keys)})
    assert three["value"] == 3 and three["high_risk"]


@pytest.mark.parametrize("bili,alb,inr,asc,enc,score,cls", [
    (1.5, 3.0, 1.5, "mild", "none", 7, "B"),
    (1.0, 4.0, 1.0, "none", "none", 5, "A"),
    (2.0, 3.5, 1.7, "none", "none", 8, "B"),        # boundaries: 2.0 -> 2, 3.5 -> 2, 1.7 -> 2
    (3.1, 2.7, 2.4, "moderate_severe", "grade3_4", 15, "C"),
])
def test_child_pugh(bili, alb, inr, asc, enc, score, cls):
    out = v("child_pugh", bilirubin_mg_dl=bili, albumin_g_dl=alb, inr=inr, ascites=asc, encephalopathy=enc)
    assert (out["value"], out["class"]) == (score, cls)


def test_meld():
    assert v("meld", bilirubin_mg_dl=0.5, inr=0.9, scr_mg_dl=0.6, dialysis_twice_past_week=False)["value"] == 6
    out = v("meld", bilirubin_mg_dl=2, inr=1.5, scr_mg_dl=1.2, dialysis_twice_past_week=False, sodium_mmol_l=130)
    assert out["value"] == 15            # 3.78 ln2 + 11.2 ln1.5 + 9.57 ln1.2 + 6.43 = 15.34
    assert out["meld_na"] == 21          # 15 + 1.32*7 - 0.033*15*7 = 20.78
    assert v("meld", bilirubin_mg_dl=1, inr=1, scr_mg_dl=1, dialysis_twice_past_week=True)["value"] == 20  # Cr -> 4
    low = v("meld", bilirubin_mg_dl=1, inr=1, scr_mg_dl=1, dialysis_twice_past_week=False, sodium_mmol_l=125)
    assert low["meld_na"] == low["value"] == 6   # sodium term only when MELD > 11
    assert v("meld", bilirubin_mg_dl=40, inr=8, scr_mg_dl=4, dialysis_twice_past_week=False)["value"] == 40


def test_pharmacy_calculations():
    d = v("weight_based_dose", weight_kg=20, dose_mg_per_kg=15, max_dose_mg=1000, doses_per_day=4)
    assert (d["value"], d["capped_at_max"], d["daily_mg"]) == (300, False, 1200)
    d = v("weight_based_dose", weight_kg=80, dose_mg_per_kg=15, max_dose_mg=1000)
    assert (d["value"], d["capped_at_max"]) == (1000, True)
    assert v("volume_for_dose", dose_mg=300, concentration_mg=120, per_volume_ml=5)["value"] == 12.5
    inf = v("infusion_rate", dose_mcg_kg_min=5, weight_kg=70, drug_mg=400, bag_volume_ml=250)
    assert inf["value"] == 13.1 and inf["concentration_mcg_ml"] == 1600
    drip = v("drip_rate", volume_ml=1000, time_min=480, drop_factor_gtt_ml=20)
    assert drip["value"] == 42 and drip["ml_per_hour"] == 125
    dil = v("dilution_c1v1", c1=10, c2=2, v2_ml=500)
    assert dil["value"] == 100 and dil["diluent_ml"] == 400
    al = v("alligation", high_percent=20, low_percent=5, target_percent=10, total_amount=300)
    assert al["value"] == 100 and al["low_strength_amount"] == 200
    with pytest.raises(ValueError):
        v("alligation", high_percent=20, low_percent=5, target_percent=25, total_amount=300)


def test_unit_conversion():
    assert v("convert_units", conversion="creatinine_umol_to_mg_dl", value=88.4)["value"] == 1.0
    assert v("convert_units", conversion="glucose_mmol_to_mg_dl", value=5.5)["value"] == 99.088
    assert math.isclose(v("convert_units", conversion="lb_to_kg", value=100)["value"], 45.359)


def test_input_checks_catch_unit_mixups_and_typos():
    with pytest.raises(ValueError, match="check units"):  # creatinine typed in umol/L
        v("crcl_cockcroft_gault", age_years=60, weight_kg=72, scr_mg_dl=88, sex="male")
    with pytest.raises(ValueError, match="unknown input"):
        v("bmi", weight_kg=70, height_cm=175, hieght=1)
    with pytest.raises(ValueError, match="missing input"):
        v("bmi", weight_kg=70)
    with pytest.raises(ValueError, match="one of"):
        v("crcl_cockcroft_gault", age_years=60, weight_kg=72, scr_mg_dl=1, sex="x")
    with pytest.raises(ValueError):
        v("ibw_devine", sex="male", height_cm=150)
    with pytest.raises(KeyError):
        C.run("no_such_calc")
    # text input from the CLI / web form is accepted
    assert v("cha2ds2_vasc", age_years="76", sex="Female", chf="no", hypertension="ใช่", diabetes="true",
             stroke_tia_thromboembolism="0", vascular_disease="ไม่มี")["value"] == 5
