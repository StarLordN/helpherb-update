import pytest

from pharmarag.answer import NOT_FOUND, SYSTEM_PROMPT, answer, check_grounding
from pharmarag.llm import OllamaClient

from .fake_ollama import FakeOllama  # noqa: F401  (also used directly below)


@pytest.fixture()
def fake():
    servers = []

    def make(replies):
        f = FakeOllama(replies)
        servers.append(f)
        return f, OllamaClient(f.url, timeout=10)

    yield make
    for s in servers:
        s.close()


def test_cited_answer_passes_grounding_check(demo_store, fake):
    f, llm = fake([{"role": "assistant", "content": "ควรระวังการใช้ร่วมกัน เพราะอาจเสริมฤทธิ์ต้านการแข็งตัวของเลือด [1][3]"}])
    a = answer("ฟ้าทะลายโจรกินร่วมกับวาร์ฟารินได้ไหม", demo_store, llm)
    assert a.mode == "llm" and a.grounded and not a.warnings
    req = f.requests[0]
    assert req["model"] == "medgemma2:e4b-q4_K_M" and req["stream"] is False
    assert req["messages"][0]["content"] == SYSTEM_PROMPT
    prompt = req["messages"][1]["content"]
    assert "[1] ยา: ฟ้าทะลายโจร" in prompt and "วาร์ฟาริน" in prompt     # sources are numbered in the prompt
    assert {t["function"]["name"] for t in req["tools"]} >= {"crcl_cockcroft_gault", "egfr_ckd_epi_2021"}


def test_uncited_or_invented_citations_are_flagged(demo_store, fake):
    _, llm = fake([{"role": "assistant", "content": "ใช้ร่วมกันได้ปลอดภัย"}])
    a = answer("ฟ้าทะลายโจรกินร่วมกับวาร์ฟารินได้ไหม", demo_store, llm)
    assert not a.grounded and any("ไม่มีการอ้างอิง" in w for w in a.warnings)
    _, llm = fake([{"role": "assistant", "content": "ปลอดภัย [9]"}])
    a = answer("ฟ้าทะลายโจรกินร่วมกับวาร์ฟารินได้ไหม", demo_store, llm)
    assert not a.grounded and any("[9]" in w for w in a.warnings)


def test_model_tool_call_runs_the_calculator(demo_store, fake):
    f, llm = fake([
        {"role": "assistant", "content": "", "tool_calls": [{"function": {
            "name": "egfr_ckd_epi_2021", "arguments": {"age_years": 50, "scr_mg_dl": 1.0, "sex": "female"}}}]},
        {"role": "assistant", "content": "eGFR 69 (egfr_ckd_epi_2021) จึงเริ่ม metformin ได้ เพราะห้ามใช้เมื่อ eGFR < 30 [1]"},
    ])
    a = answer("metformin ผู้หญิง 50 ปี creatinine 1.0 เริ่มยาได้ไหม", demo_store, llm)
    assert a.grounded, a.warnings
    assert a.tool_calls[0]["result"]["value"] == 69
    # the tool result went back to the model as a 'tool' message
    second = f.requests[1]["messages"]
    assert second[-1]["role"] == "tool" and '"value": 69' in second[-1]["content"]


def test_bad_tool_arguments_are_returned_to_the_model_not_crashing(demo_store, fake):
    f, llm = fake([
        {"role": "assistant", "content": "", "tool_calls": [{"function": {
            "name": "crcl_cockcroft_gault", "arguments": {"age_years": 60, "weight_kg": 72, "scr_mg_dl": 88, "sex": "male"}}}]},
        {"role": "assistant", "content": f"{NOT_FOUND}: ค่าครีเอตินีนน่าจะเป็นหน่วย umol/L"},
    ])
    a = answer("CrCl ของ metformin ผู้ป่วย Cr 88", demo_store, llm)
    assert "check units" in a.tool_calls[0]["error"]
    assert "check units" in f.requests[1]["messages"][-1]["content"]


def test_endless_tool_calls_are_stopped(demo_store, fake):
    call = {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "bmi",
            "arguments": {"weight_kg": 70, "height_cm": 175}}}]}
    _, llm = fake([call] * 10)
    a = answer("aspirin", demo_store, llm)
    assert a.text == NOT_FOUND and any("เกิน" in w for w in a.warnings)


def test_ollama_down_falls_back_to_sources(demo_store):
    llm = OllamaClient("http://127.0.0.1:9", timeout=2)   # nothing listens on port 9
    a = answer("simvastatin clarithromycin", demo_store, llm)
    assert a.mode == "extractive" and a.sources and any("ใช้โมเดลไม่ได้" in w for w in a.warnings)
    assert not llm.available()


def test_check_grounding_rules():
    assert check_grounding("ข้อความ [1]", 2, False) == []
    assert check_grounding(f"{NOT_FOUND} เรื่องนี้", 0, False) == []
    assert check_grounding("BMI 22.9", 0, True) == []                 # calculator result, no source text needed
    assert len(check_grounding("ข้อความ [0][3]", 2, False)) == 1


# ---- thinking mode and the tool-call round trip (Ollama docs; MedGemma 2 audit arXiv:2612.12130) ----

def test_thinking_is_off_by_default_with_low_temperature(demo_store, fake):
    f, llm = fake([{"role": "assistant", "content": "ข้อมูล [1]"}])
    answer("aspirin warning", demo_store, llm)
    req = f.requests[0]
    assert req["think"] is False
    assert req["options"]["temperature"] == 0.1 and req["options"]["num_ctx"] == 8192


def test_thinking_mode_keeps_model_sampling_and_large_budget(demo_store, fake):
    f = FakeOllama([{"role": "assistant", "content": "ข้อมูล [1]", "thinking": "..."}])
    try:
        llm = OllamaClient(f.url, think="high", timeout=10)
        answer("aspirin warning", demo_store, llm)
        req = f.requests[0]
        assert req["think"] == "high"
        assert "temperature" not in req["options"]          # greedy decoding + thinking loops
        assert req["options"]["num_ctx"] >= 16384 and req["options"]["num_predict"] >= 8192
    finally:
        f.close()


def test_assistant_turn_with_thinking_is_passed_back_unchanged(demo_store, fake):
    turn = {"role": "assistant", "content": "", "thinking": "ต้องคำนวณ BMI ก่อน",
            "tool_calls": [{"function": {"name": "bmi", "arguments": {"weight_kg": 70, "height_cm": 175}}}]}
    f, llm = fake([turn, {"role": "assistant", "content": "BMI 22.9 (bmi)"}])
    answer("aspirin", demo_store, llm)
    sent = f.requests[1]["messages"]
    assert sent[-2] == turn                                   # thinking and tool_calls kept as received
    assert sent[-1]["role"] == "tool" and sent[-1]["tool_name"] == "bmi"


def test_answer_left_only_in_thinking_is_not_shown(demo_store, fake):
    _, llm = fake([{"role": "assistant", "content": "", "thinking": "Aspirin is safe with everything"}])
    a = answer("aspirin warning", demo_store, llm)
    assert a.text == NOT_FOUND and "safe" not in a.text
    assert any("think" in w for w in a.warnings)


def test_server_rejecting_think_field_is_retried_without_it(demo_store, fake):
    f, llm = fake([{"__status": 400, "error": "think value \"false\" is not supported for this model"},
                   {"role": "assistant", "content": "ข้อมูล [1]"}])
    a = answer("aspirin warning", demo_store, llm)
    assert a.mode == "llm" and a.grounded
    assert "think" in f.requests[0] and "think" not in f.requests[1]


def test_other_server_errors_fall_back_to_sources(demo_store, fake):
    _, llm = fake([{"__status": 404, "error": "model 'medgemma2:e4b-q4_K_M' not found"}])
    a = answer("aspirin warning", demo_store, llm)
    assert a.mode == "extractive" and any("not found" in w for w in a.warnings)


def test_think_setting_is_validated():
    from pharmarag.llm import parse_think
    assert parse_think("off") is False and parse_think("on") is True and parse_think("medium") == "medium"
    with pytest.raises(ValueError):
        parse_think("turbo")
