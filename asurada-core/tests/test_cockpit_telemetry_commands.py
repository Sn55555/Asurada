from dataclasses import replace
from contextlib import contextmanager
import json
import queue
import threading
from types import SimpleNamespace
from unittest.mock import patch

import cockpit_qa
from asurada import radio_turns
from asurada.capabilities.resources import _handle_tyre_status
from asurada.corner_gear_assist import CornerGearAssistController, entry_gear_actionable, gear_preview_words
from phase3_voice_corner_gear_assist_regression import _make_state


def heard(primary, *alternatives):
    return {"transcript_text": primary, "candidates": [{"text": text} for text in alternatives]}


def test_compact_conversation_keeps_history_and_finishes_text_before_synthesis():
    history = [([{"role": "user", "content": "你在想什么"},
                 {"role": "assistant", "content": "次の走りを考えている。"}], None, (), ())]
    messages = cockpit_qa.compact_chat_messages("为什么？", history, {})
    assert [message["content"] for message in messages[-3:]] == [
        "你在想什么", "次の走りを考えている。", "为什么？"]
    phrases = queue.Queue()
    captions = []
    japanese_ready = []

    @contextmanager
    def chat(*args, **kwargs):
        def events():
            yield json.dumps({"message": {"content": '{"ja":"君の判断を知りたい。'}})
            assert phrases.empty()
            yield json.dumps({"message": {"content": '一緒に走るためだ。"'}})
            assert phrases.empty()
            assert japanese_ready == [True]
            yield json.dumps({"message": {"content": ',"zh":"为了配合，我想了解你的判断。"}'}, "done": True})
        yield events()

    with patch.object(cockpit_qa, "chat", chat):
        cockpit_qa.stream_reply(messages, phrases, captions.append, threading.Event(), None, (), compact=True,
                                 japanese_ready=lambda: japanese_ready.append(True))
    assert phrases.get_nowait() == "君の判断を知りたい。一緒に走るためだ。"
    assert phrases.empty()
    assert captions[-1] == "为了配合，我想了解你的判断。"


def test_subtitle_overlap_releases_japanese_once_and_keeps_partial_caption_hidden():
    phrases = queue.Queue()
    captions = []

    @contextmanager
    def chat(*args, **kwargs):
        def events():
            yield json.dumps({"message": {"content": '{"ja":"君の話を聞こう。'}})
            assert phrases.empty()
            yield json.dumps({"message": {"content": '","zh":"我听'}})
            assert phrases.get_nowait() == "君の話を聞こう。"
            assert captions == []
            yield json.dumps({"message": {"content": '你说。"}'}, "done": True})
        yield events()

    with patch.object(cockpit_qa, "chat", chat):
        cockpit_qa.stream_reply([], phrases, captions.append, threading.Event(), None, (),
                                 compact=True, overlap_subtitles=True)
    assert phrases.empty()
    assert captions == ["我听你说。"]


def test_driver_identity_correction_follows_the_active_conversation():
    turns = [
        ("你有没有什么朋友啊", "friend"),
        ("他不就是我吗你为什么分不出来我", "correction"),
        ("那我是谁", "identity"),
        ("那你觉得分不出来我", "followup"),
    ]
    previous = ""
    for question, kind in turns:
        assert cockpit_qa.driver_identity_reply(question, previous) == cockpit_qa.DRIVER_IDENTITY_LINES[kind]
        previous = question
    assert cockpit_qa.driver_identity_reply("那你觉得分不出来我", "左前翼伤多少") is None
    assert cockpit_qa.driver_identity_reply("阿斯拉达，你是谁？") is None


def test_spa_wing_homophones_require_agreeing_asr_and_live_damage():
    state = _make_state(track="Spa")
    state.raw["wing_damage_pct"] = {"front_left": 43, "front_right": 0}
    for raw in ("潜域损伤情况怎么样需要进站吗", "报告我的钱已损伤情况"):
        assert cockpit_qa.cockpit_wing_intent(heard(raw, "前易损伤")) == "clarify"
    assert cockpit_qa.cockpit_wing_intent(heard("潜易损伤了", "前翼损伤了")) == "candidate"
    assert cockpit_qa.cockpit_wing_intent(heard("潜易损伤了", "前翼损伤了", "引擎损伤了")) == "clarify"
    with patch.object(cockpit_qa, "cockpit_current_state", return_value=state):
        assert cockpit_qa.cockpit_wing_answer(None, [], "candidate")[1] == "左前翼损伤 43%。右前翼损伤 0%。"
        state.raw["wing_damage_pct"] = {}
        assert cockpit_qa.cockpit_wing_answer(None, [], "candidate")[1] == "你问的是前翼损伤吗？"


def test_cockpit_attack_drops_changed_front_car_space_and_original_deadline():
    state = _make_state(track="Spa")
    state.player.position = 3
    state.rivals = [replace(state.player, position=2, car_index=4)]
    state.raw.update(session_time_s=100., marshal_zone_flag=0, pit_status_code=0)
    pick = {"id": "duel", "target": 4, "clock_s": 100., "window_supported": True,
            "traffic_close": False, "instruction": {"phase": "commit", "action": "outside_carry",
                                                   "speak_by_s": 101.}}
    state.decision_record = SimpleNamespace(arbitration={"attack_selection": pick})
    with patch.object(cockpit_qa, "cockpit_current_state", return_value=state), patch.object(
            cockpit_qa, "now_ms", return_value=state.source_timestamp_ms):
        offered = cockpit_qa.cockpit_attack_window(None, [])
        assert offered and cockpit_qa.cockpit_attack_window(None, [], offered)
        state.rivals[0].car_index = 5
        assert cockpit_qa.cockpit_attack_window(None, [], offered) is None
        state.rivals[0].car_index = 4
        pick["traffic_close"] = True
        assert cockpit_qa.cockpit_attack_window(None, [], offered) is None
        pick["traffic_close"] = False
        pick["clock_s"] = state.raw["session_time_s"] = 101.
        pick["instruction"]["speak_by_s"] = 103.
        assert cockpit_qa.cockpit_attack_window(None, [], offered) is None


def test_cockpit_accepts_short_gear_commands_without_a_corner_prefix():
    for text in ("打开档位建议", "开档位建议", "阿斯拉达，开挡位建议。"):
        assert cockpit_qa.cockpit_gear_intent(heard(text)) == "enable_corner_gear_assist"
    for text in ("关闭档位建议", "关档位建议", "阿斯拉达，关挡位建议。"):
        assert cockpit_qa.cockpit_gear_intent(heard(text)) == "disable_corner_gear_assist"
    assert cockpit_qa.cockpit_gear_intent(heard("档位建议开了吗")) == "corner_gear_assist_status"
    assert cockpit_qa.cockpit_gear_intent(heard("关挡位建义", "关档位建议")) == "disable_corner_gear_assist"
    assert cockpit_qa.cockpit_gear_intent(heard("开档位建议", "关档位建议")) is None
    assert not cockpit_qa.unclear_switch("关灯")


def test_gear_preview_uses_one_entry_slot_and_suppresses_after_braking():
    row = {"number": 1, "apex_m": 500, "gear": 2, "alternate_gear": 3, "reference_only": True,
           "entry_gear_by_m": 401, "approach_kph": 180, "exit_preview_gear": 3,
           "exit_preview_alternate_gear": 4, "exit_preview_required": True}
    layout = {"track": "Example", "length_m": 1000, "anchors": [{"number": 1, "apex_m": 500}],
              "turns": [row]}
    with patch.object(radio_turns, "_layouts", return_value={"example": layout}):
        try:
            target, = CornerGearAssistController._layout_targets("Example", 1000)
            assert target.words == "入弯2档，出弯3档。"
            assert gear_preview_words(2, 3)[1] == "進入は2速、出口は3速。"
            state = _make_state(lap_distance_m=267)
            state.player.speed_kph = 180
            state.player.pit_status = "NONE"
            state.raw.update(gear=6, throttle=.8, brake=0, marshal_zone_flag=0)
            assert entry_gear_actionable(state, target.to_dict(), 2)
            state.raw["brake"] = .2
            assert not entry_gear_actionable(state, target.to_dict(), 2)
        finally:
            CornerGearAssistController._layout_targets.cache_clear()
            radio_turns.verified_turns.cache_clear()


def test_cockpit_uses_a_ranked_gear_alternative_only_with_matching_context():
    assert cockpit_qa.cockpit_gear_intent(heard(
        "关掉弯道挡位建义", "关闭弯道挡位提示")) == "disable_corner_gear_assist"
    assert cockpit_qa.cockpit_gear_intent(heard(
        "打开弯道挡位提示", "关闭弯道挡位提示")) is None
    assert cockpit_qa.cockpit_gear_intent(heard(
        "关闭书房柜清理", "关闭弯道挡位提示")) is None
    for transcript in ("关闭书房柜清理", "开启入管党会建议", "开启入安导会建议"):
        assert cockpit_qa.unclear_switch(transcript)
        assert cockpit_qa.cockpit_gear_intent(heard(transcript)) is None


def test_spa_tyres_distinguish_wear_damage_and_unsupported_life(tmp_path):
    for question in ("阿斯拉达，报告胎水。", "报告胎损", "胎耗多少", "轮胎损耗怎么样"):
        assert cockpit_qa.cockpit_tyre_intent(question) == "tyre_wear"
    assert cockpit_qa.cockpit_tyre_intent("轮胎有损伤吗") == "tyre_damage"
    assert cockpit_qa.cockpit_tyre_intent("我的轮胎能撑几圈") == "tyre_wear_outlook"
    assert cockpit_qa.cockpit_tyre_intent("为什么轮胎会受损") is None
    state = _make_state(lap_number=13, track="Spa")
    tyre = state.player.tyre
    tyre.wear_pct, tyre.age_laps, tyre.compound = 26.25, 12, "C3"
    state.raw.update(pit_status_code=0, tyres_wear_pct=[26, 26, 24, 29], tyres_damage_pct=[26, 26, 24, 29])
    with patch.object(cockpit_qa, "cockpit_snapshot", return_value=({}, tmp_path)), patch.object(
            cockpit_qa, "decode_snapshot", return_value=state):
        ja, zh = cockpit_qa.cockpit_tyre_answer(None, "tyre_damage")
        assert "損傷の数値は確認できない" in ja and "无" not in zh and "额外损伤" in zh
        ja, zh = cockpit_qa.cockpit_tyre_answer(None, "tyre_wear_outlook")
        assert "29.0" in ja and "右前轮磨损最高，29.0%" in zh
        assert "推定できない" in ja and "暂不能估计还能跑几圈" in zh
        state.raw["tyres_damage_pct"][-1] = 58
        ja, zh = cockpit_qa.cockpit_tyre_answer(None, "tyre_wear")
        assert "右フロントの摩耗が最大で29.0%" in ja and "右前轮磨损最高，29.0%" in zh
        assert "58" not in ja and "58" not in zh
        ja, zh = cockpit_qa.cockpit_tyre_answer(None, "tyre_damage")
        assert "右フロント、損傷58パーセント" in ja and "右前轮损伤读数 58%，磨损 29%" in zh
        answer, _ = _handle_tyre_status(state=state, query_kind="tyre_status",
                                       schema_metadata={"query_text": "报告胎损"})
        assert "右前轮磨损最高，29.0%" in answer and "58" not in answer


def test_stale_tyre_answer_does_not_use_an_old_snapshot():
    with patch.object(cockpit_qa, "cockpit_snapshot", side_effect=ValueError("latest_snapshot_not_current")):
        _, zh = cockpit_qa.cockpit_tyre_answer(None, "tyre_wear_outlook")
    assert zh == "没有新的遥测，暂不能判断轮胎状态。"


def test_cockpit_position_refuses_time_trial_placeholder_and_mismatched_session(tmp_path):
    assert cockpit_qa.cockpit_position_intent("我现在排名怎么样")
    assert cockpit_qa.cockpit_position_intent("阿斯拉达，我现在排在第几名？")
    assert not cockpit_qa.cockpit_position_intent("日本站最后谁是第一名")
    state = _make_state(track="Montreal")
    row = {"session_uid": state.session_uid, "session_epoch": state.session_epoch}
    scope = [state.session_uid, state.session_epoch]
    state.player.position = 1
    state.raw.update(session_type="Time Trial", timing_mode="time_trial")
    with patch.object(cockpit_qa, "cockpit_snapshot", return_value=(row, tmp_path)), patch.object(
            cockpit_qa, "decode_snapshot", return_value=state):
        assert cockpit_qa.cockpit_position_answer(None, scope)[1] == "现在是计时赛，没有比赛名次。"
        state.raw.update(session_type="Race", timing_mode="race_like")
        state.player.position = 4
        assert cockpit_qa.cockpit_position_answer(None, scope)[1] == "当前排名第 4。"
        assert cockpit_qa.cockpit_position_answer(None, ["old", 0])[1] == "暂时没有可用的最新名次数据。"


def test_replay_live_rival_questions_and_followup_without_resolving_fiction(tmp_path):
    state = _make_state(track="Montreal")
    row = {"session_uid": state.session_uid, "session_epoch": state.session_epoch}
    scope = [state.session_uid, state.session_epoch]
    state.raw.update(session_type="Time Trial", timing_mode="time_trial_disabled")
    state.player.position = 1
    focus = ()
    with patch.object(cockpit_qa, "cockpit_snapshot", return_value=(row, tmp_path)), patch.object(
            cockpit_qa, "decode_snapshot", return_value=state):
        for text, expected in (
            ("我后面是谁", ("rear",)), ("我后面是谁的车", ("rear",)),
            ("我后面不是汉密尔顿吗", ("rear",)), ("前车跟我差多少秒", ("front",)),
            ("是谁", ("front",)), ("阿斯拉达，前车和后车都是谁？", ("front", "rear")),
        ):
            focus = cockpit_qa.cockpit_rival_intent(text, focus)
            assert focus == expected
            ja, zh = cockpit_qa.cockpit_rival_answer(None, scope, focus)
            assert "タイムトライアル" in ja and zh == "现在是计时赛，遥测没有前后对手和比赛时差。"
    assert not cockpit_qa.cockpit_rival_intent("是谁")
    assert not cockpit_qa.cockpit_rival_intent("后车为什么进站", ("rear",))
    assert not cockpit_qa.cockpit_rival_intent("日本站新条前面是谁")


def test_cockpit_rival_answer_uses_rank_side_and_confirmed_gap(tmp_path):
    state = _make_state(track="Spain")
    row = {"session_uid": state.session_uid, "session_epoch": state.session_epoch}
    scope = [state.session_uid, state.session_epoch]
    state.raw.update(session_type="Race", timing_mode="race_like")
    p = state.player
    p.position, p.gap_ahead_s, p.gap_behind_s = 3, 1.245, 3.0
    p.gap_confidence_ahead, p.gap_confidence_behind = "high", "medium"
    state.rivals = [replace(p, position=4, car_index=5, name="汉密尔顿"),
                    replace(p, position=2, car_index=4, name="诺里斯")]
    with patch.object(cockpit_qa, "cockpit_snapshot", return_value=(row, tmp_path)), patch.object(
            cockpit_qa, "decode_snapshot", return_value=state):
        ja, zh = cockpit_qa.cockpit_rival_answer(None, scope, ("front", "rear"))
        assert ja == "前の順位はノリス。差は1.245秒。後ろの順位はハミルトン。タイム差は確認できない。"
        assert zh == "排名前一位是诺里斯。时差 1.245 秒。排名后一位是汉密尔顿。时差暂时无法确认。"
        assert "暂时没有" in cockpit_qa.cockpit_rival_answer(None, ["old", 0], ("front",))[1]
        state.rivals.pop()
        assert "1.245" not in cockpit_qa.cockpit_rival_answer(None, scope, ("front",))[1]
        p.position = 1
        assert "没有排名在你前面的车" in cockpit_qa.cockpit_rival_answer(None, scope, ("front",))[1]
