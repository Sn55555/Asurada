import csv
from importlib.resources import files

import pytest

from asurada.tv_dialogue import tv_dialogue_lines
from asurada.tv_driving_cards import driving_alert_words, driving_phrases, driving_query_words
import tv_replay_driving as replay


def test_all_reviewed_driving_cards_have_independent_voice_replays(monkeypatch, tmp_path):
    # The shipped checkout can run this regression without private race logs.
    monkeypatch.setattr(replay, "ARCHIVE", tmp_path / "unavailable")
    rows = replay.replay_cases()
    with files("asurada").joinpath("dialogue_assets/review_driving.tsv").open(encoding="utf-8") as src:
        ledger = list(csv.DictReader(src, delimiter="\t"))
    assert len(ledger) == len({row["line_id"] for row in ledger}) == 137
    from asurada.tv_conversation import SOCIAL_SCENES
    from tv_replay_social import scene_case
    assist = next(scene for scene in SOCIAL_SCENES if scene.line_id == "tv34-105268")
    result = scene_case(assist)
    assert result["positive"] and result["negative"]
    assert set(rows) | {assist.line_id} == {row["line_id"] for row in ledger if row["status"] == "used"}
    phrases = set(driving_phrases())
    for row in ledger:
        line_id = row["line_id"]
        assert line_id in tv_dialogue_lines() and row["reason"]
        if line_id not in rows:
            continue
        result = rows[line_id]
        assert result["positive"] and result["negative"], (line_id, result)
        assert set(row["channels"].split("/")) == {c["channel"] for c in result["checks"]}
        for check in result["checks"]:
            assert (line_id, check["spoken"], check["japanese"]) in phrases


def test_reference_geometry_is_limited_to_measured_game_layout_and_active_session():
    st, _ = replay._fixture("miami_right_angle")
    assert driving_query_words(st, "前面这个弯是直角吗")["tv_dialogue_id"] == "tv13-028368"
    st.track = "Austria"
    assert driving_query_words(st, "前面这个弯是直角吗") is None
    st.track = "Miami"
    st.raw["session_paused"] = True
    assert driving_query_words(st, "前面这个弯是直角吗") is None


@pytest.mark.parametrize("speed,limit,expect", [(79,80,False), (92,80,True), (92,None,False)])
def test_pit_speed_alert_requires_an_observed_limit(speed, limit, expect):
    state, _ = replay._fixture("pit")
    state.raw.update(pit_status_code=1, pit_lane_timer_active=True, pit_speed_limit_kph=limit)
    state.player.speed_kph = speed
    alert = driving_alert_words(state, "NONE", "")
    assert bool(alert and alert["tv_dialogue_id"] == "tv01-087006") is expect


def test_absent_car_positions_cannot_establish_complete_grid_clearance():
    from asurada.vehicle_contact import closest_racing_car, racing_car_clearance

    player = {"x":0., "z":0.}
    lap = {"all_cars":[{"car_index":i, "result_status":2} for i in range(22)]}
    motion = {"world_position":player, "all_cars":[
        {"car_index":i, "world_position":{"x":i*550., "z":0.}} for i in range(22)]}
    assert racing_car_clearance(motion, lap, 0) == (550., True)
    motion["all_cars"][21]["world_position"] = {}
    assert racing_car_clearance(motion, lap, 0) == (550., False)
    assert closest_racing_car(motion, lap, 0) == 550.


@pytest.mark.parametrize("question", [
    "维修区通道为什么要减速", "维修区限速多少", "为什么没能转过那个弯",
    "下一个弯我能超过去吗", "这条直道我现在全油门了要不要收油",
    "这段直道现在能给油吗", "我眼前发黑，这段直道现在能给油吗",
    "轮胎已经超过极限了还能在倾斜弯外侧加速吗", "倾斜弯里方向盘该怎么握",
    "雨里这里有黄旗吗",
])
def test_reports_and_story_lines_are_not_mic_answers(question):
    from asurada.tv_driving_cards import driving_query_matches
    assert not driving_query_matches(question)


def test_corner_type_does_not_answer_a_request_for_the_turn_number():
    state, _ = replay._fixture("hairpin")
    answer = driving_query_words(state, "前面是几号弯")
    assert answer is None
    assert driving_query_words(state, "下一个是什么弯")["tv_dialogue_id"] == "tv11-080420"


def test_brake_zone_reply_distinguishes_approach_from_arrival():
    approaching, _ = replay._fixture("braking_approach")
    inside, _ = replay._fixture("braking")
    assert driving_query_words(approaching, "前面到刹车区了吗") is None
    assert driving_query_words(inside, "前面到刹车区了吗")["tv_dialogue_id"] == "tv36-073858"
    assert "已经到" in driving_query_words(inside, "现在到刹车区了吗")["tv_dialogue_zh"]


def test_floor_damage_answer_observes_the_part_the_driver_named():
    state, _ = replay._fixture("body")
    state.raw.update(floor_damage_pct=0, sidepod_damage_pct=81)
    assert driving_query_words(state, "底板都伤成这样还能推吗") is None
    assert driving_query_words(state, "车身都伤成这样还能推吗")["tv_dialogue_id"] == "tv01-111815"
