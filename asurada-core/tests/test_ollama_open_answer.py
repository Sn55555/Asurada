from asurada import llm_explainer
from asurada.llm_explainer import LlmExplainer, LlmExplainerRequest, OllamaLlmExplainerBackend
import json
import pytest


def test_companion_history_only_repeats_delivered_answers(monkeypatch):
    def turn(request_id, question, answer, status):
        return ({"request_id": request_id, "transcript_text": question},
                {"request_id": request_id, "speak_text": answer, "metadata": {"delivery_status": status}})

    queries, replies = zip(turn("first", "我怎么练？", "先稳住节奏。", "displayed"),
                          turn("second", "接下来呢？", "已经过时的答句", "cancelled"))
    request = LlmExplainerRequest("session", "third", "third", "open_fallback", "用一句话提醒我。",
                                  "test", 1000, {"conversation_snapshot": {
                                      "recent_user_queries": queries, "recent_responses": replies},
                                      "state_snapshot": {"track": "private telemetry"}}, "companion_chat")
    def post(url, *, body, **kwargs):
        assert url == "http://127.0.0.1:11434/api/chat"
        assert {"role": "assistant", "content": "先稳住节奏。"} in body["messages"]
        assert "已经过时的答句" not in str(body) and "private telemetry" not in str(body)
        assert body["messages"][-1]["content"] == request.normalized_query_text
        return {"done": True, "message": {"content": "先稳住节奏。"}}

    monkeypatch.setattr(llm_explainer, "request_json", post)
    result = LlmExplainer(backend=OllamaLlmExplainerBackend()).run(request=request)
    assert result.status == "completed" and result.response["answer_text"] == "先稳住节奏。"


def test_race_answer_without_evidence_uses_existing_fallback(monkeypatch):
    request = LlmExplainerRequest("session", "turn", "req", "open_fallback", "车况怎样？",
                                  "test", 1000, {"state_snapshot": {}})
    def post(url, *, body, **kwargs):
        assert body["format"]["properties"]["claims"]
        return {"done": True, "message": {
            "content": '{"status":"answerable","answer_text":"前翼受损。","confidence":0.9,"reason_fields":[]}' }}

    monkeypatch.setattr(llm_explainer, "request_json", post)
    result = LlmExplainer(backend=OllamaLlmExplainerBackend()).run(request=request)
    assert result.response is None and result.fallback_reason == "llm_invalid_evidence"


@pytest.mark.parametrize("ahead,behind,reported,ok", [
    (0.75, 0.283, "0.283", True), (0.75, 0.283, "0.28", True),
    (0.75, 0.283, "0.238", False), (0.75, 0.283, "0", False),
    (0.283, 0.283, "0.283", False),
])
def test_open_race_binds_spoken_gap_to_one_cited_source(monkeypatch, ahead, behind, reported, ok):
    state = {"gap_ahead_s": ahead, "gap_behind_s": behind, "rear_rival": {"name": "角田"}}
    request = LlmExplainerRequest("session", "turn", "req", "open_fallback", "要注意什么？",
                                  "test", 1000, {"state_snapshot": state})
    def post(url, *, body, **kwargs):
        facts = json.loads(body["messages"][-1]["content"])["facts"]
        assert facts == {"ahead": ahead, "behind": behind, "rear": "角田"}
        return {"done": True, "message": {"content": json.dumps(
            {"answer": f"角田落后{reported}秒。", "evidence": ["ahead", "behind"]})}}
    monkeypatch.setattr(llm_explainer, "request_json", post)
    result = LlmExplainer(backend=OllamaLlmExplainerBackend()).run(request=request)
    if ok:
        assert result.response["answer_text"] == f"角田落后{reported}秒。"
        assert result.response["claims"][0]["refs"] == ["state_snapshot.gap_behind_s"]
        assert "state_snapshot.rear_rival.name" in result.response["reason_fields"]
    else:
        assert result.fallback_reason == "llm_invalid_evidence"


def test_race_timeout_has_its_own_bilingual_radio_line():
    from asurada.capabilities.session import _handle_open_fallback
    from asurada.query_voice_segments import segments
    text, code = _handle_open_fallback(state=None, query_kind="open_fallback",
                                       schema_metadata={"explanation_failure": "llm_timeout"})
    assert (text, code) == ("赛况分析超时了。", "QUERY_OPEN_FALLBACK")
    assert segments(text, "ja", {})[0][1:3] == ("状況分析が時間内に終わらなかった。", False)


def test_free_gap_translation_preserves_observed_gap_and_time_scope():
    from asurada.race_translation import gap_translation_error
    source = "后车角田仅落后0.283秒，需紧急防守。"
    assert gap_translation_error(source, "後ろの角田との差は０．２８３秒。守れ。") is None
    both = "前车差 0.4 秒，后车差 1.8 秒。"
    assert gap_translation_error(both, "後ろの車は1.8秒、前の車は0.4秒。") is None
    assert gap_translation_error(both, "前の車は1.8秒、後ろの車は0.4秒。")
    assert gap_translation_error(source, "前の車との差は0.283秒。守れ。")
    for changed in ("角田は先ほどのラップで0.283秒後ろだ。守れ。", "角田が0.283秒まで追いついてきた。守れ。",
                    "角田は0.238秒後ろだ。守れ。", "後ろの角田は0.283秒差だ。"):
        assert gap_translation_error(source, changed)


@pytest.mark.parametrize("model_unit,accepted", [("秒", True), ("米", False)])
def test_open_race_slot_has_exactly_one_correct_unit(monkeypatch, model_unit, accepted):
    request = LlmExplainerRequest("session", "turn", "req", "overall_situation", "局势怎么样",
                                  "test", 1000, {"state_snapshot": {"gap_behind_s": 0.283}})
    def post(url, **kwargs):
        return {"done": True, "message": {"content": json.dumps(
            {"answer": "后车落后{{behind}} " + model_unit + "。", "evidence": ["behind"]})}}
    monkeypatch.setattr(llm_explainer, "request_json", post)
    result = LlmExplainer(backend=OllamaLlmExplainerBackend()).run(request=request)
    if accepted:
        assert result.response["answer_text"] == "后车落后0.283秒。"
    else:
        assert result.fallback_reason == "llm_invalid_evidence"


def test_japanese_gap_keeps_the_driver_separate_from_fractional_seconds():
    from asurada.race_translation import dialogue_cache_text, japanese_radio_reading
    assert japanese_radio_reading("後車角田0.283秒遅れ。") == "後ろの車、ツノダは、ゼロてん、にいはちさん秒遅れ。"
    assert dialogue_cache_text("后车落后0.283秒。", "ja").startswith("dialogue-gap-v2:")
    assert dialogue_cache_text("后车落后0.283秒。", "zh").startswith("dialogue-v1:")


def test_mic_defaults_to_local_open_racing_and_respects_explicit_disable(monkeypatch):
    from asurada.voice_input import VoiceInputCoordinator
    monkeypatch.setattr(LlmExplainer, "from_env", classmethod(lambda cls: cls()))
    monkeypatch.delenv("ASURADA_LLM_SIDECAR_BACKEND", raising=False)
    monkeypatch.delenv("ASURADA_LLM_SIDECAR_ENABLED", raising=False)
    voice = VoiceInputCoordinator(local_race_default=True, review_service=False)
    assert voice.local_race_default and not voice.enable_llm_sidecar
    assert isinstance(voice.llm_explainer.backend, OllamaLlmExplainerBackend)
    monkeypatch.setenv("ASURADA_LLM_SIDECAR_ENABLED", "0")
    disabled = VoiceInputCoordinator(local_race_default=True, review_service=False)
    assert not disabled.local_race_default and not disabled.enable_llm_sidecar
