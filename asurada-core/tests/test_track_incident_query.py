import pytest

from asurada.capabilities.session import race_incident_phrases, race_incident_question
from phase3_voice_regression import make_state
from tv_replay_driving import _ask


@pytest.mark.parametrize("words", [
    "前面一千五百米有事故吗", "前方1.5公里处有没有撞车", "前方出事故了没",
    "本区的事故在哪里", "前面哪儿出了事故", "前面的事故严不严重", "事故是不是在下个弯",
])
def test_incident_location_question_preempts_front_gap(words):
    job = _ask(make_state(), words, "ask-track")
    assert (job["action_code"], job["speak_text"]) == (
        "QUERY_TRACK_INCIDENT", "还无法确认那里是否有事故。",
    )
    assert not job["metadata"].get("tv_dialogue_id")


@pytest.mark.parametrize("words", ["前车离我多少秒", "刚才我和谁撞了", "我刚才碰到前车了吗",
                                    "前面那辆车是谁", "前方黄旗可以超车吗"])
def test_gap_personal_contact_and_flag_rules_remain_separate(words):
    assert not race_incident_question(words)
    job = _ask(make_state(), words, "other-topic")
    assert job.get("action_code") != "QUERY_TRACK_INCIDENT"
    if words == "前车离我多少秒":
        assert job["action_code"] == "QUERY_FRONT_GAP"


@pytest.mark.parametrize("flag,event,reading", [
    (3, "COLL", "本区黄旗，减速。事故情况还无法确认。"),
    (3, "RDFL", "本区黄旗，减速。事故情况还无法确认。"),
    (1, "COLL", "还无法确认那里是否有事故。"),
    (None, "RDFL", "赛控已发出红旗。事故情况还无法确认。"),
])
def test_control_evidence_cannot_locate_an_accident(flag, event, reading):
    state = make_state()
    state.raw.update(marshal_zone_flag=flag, event_code=event,
                     event_detail={"vehicle_1_idx": 1, "vehicle_2_idx": 2})
    job = _ask(state, "前面一千五百米有事故吗", "incident-location")
    assert job["speak_text"] == reading
    assert any(zh == reading and ja for _, zh, ja in race_incident_phrases())
