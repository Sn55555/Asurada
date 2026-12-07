from asurada.conversation_context import ConversationContext
from asurada.llm_explainer import build_llm_explainer_request
from asurada.transcript_router import TranscriptRouteDecision
from asurada.tv_dialogue_reference import companion_tv_examples
from phase3_companion_mode_regression import _make_state


def test_model_request_keeps_source_exchange_separate_from_race_evidence():
    def request(lane, *, speed=0, result=None):
        route = TranscriptRouteDecision("routed", lane, "open_fallback", True, False, True, "test")
        state = _make_state(source_timestamp_ms=1000)
        state.player.speed_kph = speed
        state.raw["result_status"] = result
        return build_llm_explainer_request(
            interaction_session_id="session", turn_id="turn", request_id="query",
            normalized_query_text="我的驾驶技术怎么样？", route_decision=route,
            state=state, primary_message=None,
            conversation_context=ConversationContext(),
        )

    companion = request("companion")
    assert companion.metadata["tv_dialogue_examples"][0] == {
        "source_id": "tv06-057338", "reply": "我看得出你有一点进步。",
        "previous_speaker": "风见隼斗", "previous_turn": "我的驾驶技术怎么样？",
    }
    assert "tv_dialogue_examples" not in companion.state_summary
    assert "tv_dialogue_examples" not in request("explainer").metadata
    assert "tv_dialogue_examples" not in request("companion", speed=140).metadata
    assert "tv_dialogue_examples" not in request("companion", result=2).metadata


def test_reference_search_uses_the_archive_beyond_fixed_radio_and_can_abstain():
    assert companion_tv_examples("尾流跟车到底怎么回事")[0]["source_id"] == "tv08-089356"
    assert companion_tv_examples("怎么回事") == []
    assert companion_tv_examples("我在做巧克力蛋糕，你愿意吃吗？") == []
