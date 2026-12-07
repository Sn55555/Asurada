"""Recheck the original race bindings using complete microphone turns and scheduled broadcasts."""

from copy import deepcopy
from dataclasses import replace
import os
from unittest.mock import patch

from asurada.models import StrategyDecision
from asurada.output import ConsoleVoiceOutput
from asurada.tv_dialogue import tv_dialogue_line
from asurada.tv_race_radio import race_radio_phrases
from personality_acceptance_regression import low_load_state
import personality_pit_advice_regression as pit
from phase3_voice_regression import FakeSpeechBackend, make_strategy_decision
from tv_replay_driving import _ask


def _running_car():
    state = low_load_state(stage=2, kind=None)
    state.raw.update(
        fuel_in_tank=2.75, fuel_capacity=50, fuel_laps_remaining_source="unknown",
        tyres_wear_pct=[1.5]*4, tyres_damage_pct=[0]*4, tyre_blisters_pct=[0]*4, brakes_damage_pct=[0]*4,
        wing_damage_pct=dict(front_left=0, front_right=0, rear=0), floor_damage_pct=0, diffuser_damage_pct=0,
        sidepod_damage_pct=0, gearbox_damage_pct=0, engine_damage_pct=0,
        engine_components_damage_pct=dict(mguh=0, energy_store=0, control_electronics=0, ice=0, mguk=0, turbo_charger=0),
        engine_blown=False, engine_seized=False, drs_fault=False, ers_fault=False)
    state.player.tyre.wear_pct = 1.5
    state.player.position = 4
    state.player.gap_ahead_s = 1.276
    state.player.gap_confidence_ahead = "high"
    state.player.gap_source_ahead = "official_lapdata_adjacent"
    return state


def _result(line_id, cue, job, wrong, expected, evidence, channel):
    meta = job.get("metadata", {})
    actual = job.get("speak_text", "")
    ja = meta.get("tv_dialogue_ja")
    if not ja:
        # The legacy scheduler can identify a fixed WAV by source ID plus its
        # exact broadcast text instead of carrying the Japanese in the job.
        if channel == "主动播报":
            ja = next((ja for i, zh, ja in race_radio_phrases() if (i, zh) == (line_id, actual)), "")
        elif actual == tv_dialogue_line(line_id).chinese:
            ja = tv_dialogue_line(line_id).japanese
    observed = meta.get("tv_dialogue_id")
    return dict(channel=channel, utterance=cue, spoken=actual, japanese=ja, observed_id=observed,
                positive=(observed == line_id and expected == actual and bool(ja)),
                negative=wrong.get("metadata", {}).get("tv_dialogue_id") != line_id,
                evidence=evidence)


def _telemetry():
    samples = (
        ("tv28-068915", "燃油够跑吗", "凭现有数据还无法判断。", "没有可用的剩余圈数估算；反例为油箱读数已到零。"),
        ("tv07-091524", "我现在排第几", "第4名。", "比赛计时有第4名读数；反例为无有效名次。"),
        ("tv36-080295", "前车差多少秒", "1.276 秒。", "官方相邻车间隔为1.276秒；反例为间隔置信度不足。"),
        ("tv07-108257", "现在轮胎怎么样", "四轮磨损相同。四轮平均磨损 1.5%，这套 Medium 已跑 5 圈。轮胎没有损伤。", "四轮磨损1.5%，没有损伤或起泡；反例为右后轮受损。"),
        ("tv02-123043", "车有受损吗", "未发现赛车受损。", "整车已知损伤均为零、无故障；反例为 DRS 故障。"),
    )
    for line_id, question, expected, evidence in samples:
        state = _running_car()
        neg = deepcopy(state)
        if line_id == "tv28-068915":
            neg.raw["fuel_in_tank"] = 0
        elif line_id == "tv07-091524":
            neg.player.position = 0
        elif line_id == "tv36-080295":
            neg.player.gap_confidence_ahead = "medium"
        elif line_id == "tv07-108257":
            neg.raw["tyres_damage_pct"] = [0, 5, 0, 0]
        else:
            neg.raw["drs_fault"] = True
        yield line_id, _result(line_id, question, _ask(state, question, line_id), _ask(neg, question, line_id + "-neg"),
                               expected, "构造比赛遥测，走完整麦克风转写入口。" + evidence, "我问它答")


def _legacy_social():
    samples = (
        ("tv01-087485", "你是谁", "你说的人是谁", "问的是阿斯拉达自己的身份。"),
        ("tv03-115374", "刚才多谢啦", "谢谢你，前翼怎么样了", "车手致谢；后面还有车况问题时不能用这一句盖过提问。"),
        ("tv16-091186", "你可真了不起啊", "我没说你真厉害", "关系阶段2、启用幽默；车手赞扬与否定语意相反。"),
        ("tv36-130957", "我们一起去拿冠军吧", "我们要不要去拿冠军", "车手直接表达争冠意愿；摇摆着征求意见不能当成承诺。"),
        ("tv37-101115", "这是我们一起赢的", "这是我们一起赢的", "正式完赛第一名；同样的车手原话在第二名时不能获得胜利回答。"),
        ("tv37-101987", "谢谢你，这感觉太棒了", "谢谢你，这感觉太棒了", "正式完赛；同样的车手原话在比赛中途不能触发赛后回应。"),
    )
    for line_id, said, other, evidence in samples:
        state = low_load_state(stage=2, kind=None)
        neg = deepcopy(state)
        if line_id.startswith("tv37"):
            state.raw["result_status"] = 3
            state.player.position = 1
            if line_id == "tv37-101115":
                neg.raw["result_status"] = 3
                neg.player.position = 2
        job = _ask(state, said, line_id)
        wrong = _ask(neg, other, line_id + "-neg")
        check = _result(line_id, said, job, wrong, tv_dialogue_line(line_id).chinese,
                        "构造低负荷比赛状态，走完整麦克风转写入口。" + evidence, "我问它答")
        check["rejected_question"] = other
        yield line_id, check


def _broadcast(state, decision=None):
    output = ConsoleVoiceOutput(backend=FakeSpeechBackend())
    try:
        event = output.emit(decision or StrategyDecision([]), state=state, render=False)["event"]
        if event["event_type"] == "start":
            return output.backend._handles[-1]["job"]
        return {}
    finally:
        output.shutdown()


def _grid(lights):
    state = low_load_state(kind=None)
    state.lap_number = 1
    state.player = replace(state.player, speed_kph=0, lap=1)
    state.rivals = [replace(state.player, car_index=10, position=state.player.position + 1, pit_status="NONE")]
    state.raw.update(event_code="STLG", event_detail={"num_lights":lights}, session_type="Race", result_status=2)
    decision = make_strategy_decision(state=state, code="NONE", title="无策略变化", detail="", priority=0)
    decision.debug["arbiter_v2"]["output"]["final_voice_action"]["code"] = "NONE"
    return _broadcast(state, decision)


def _pit_follow_up(window):
    captured = []
    make_frame, start = pit.make_frame, FakeSpeechBackend.start

    def frame(row):
        state = make_frame(row)
        if window:
            state.raw["shadow_session"] = {"ideal":state.lap_number, "latest":state.lap_number + 1}
        return state

    def remember(backend, job):
        if job.action_code == "PERSONALITY_PIT_INSIST":
            captured.append(job.to_dict())
        return start(backend, job)

    with patch.object(pit, "make_frame", frame), patch.object(FakeSpeechBackend, "start", remember):
        pit.run_case(0)
    assert len(captured) == 1
    return captured[0]


def _scheduled():
    for line_id, kind, expected, cue in (
        ("tv03-104033", "fastest_lap", "这是你目前最快的一圈。", "本车跑出目前最快圈"),
        ("tv28-031734", "minor_offtrack", "刚才跑宽了。别偏离行驶线。", "本车刚刚跑宽、已回到低负荷路段"),
    ):
        job = _broadcast(low_load_state(kind=kind))
        busy = _broadcast(low_load_state(kind=kind, safe=False))
        yield line_id, _result(line_id, cue, job, busy, expected, "构造本车事件；反例为驾驶负荷高。", "主动播报")
    line_id = "tv18-059462"
    yield line_id, _result(line_id, "相邻发车格静止，首盏灯亮", _grid(1), _grid(5),
                           tv_dialogue_line(line_id).chinese, "构造相邻发车格；首次观察已到第五盏灯则静默。", "主动播报")
    line_id = "tv23-069262"
    yield line_id, _result(line_id, "首停窗口内胎耗仍高，车手继续留在赛道", _pit_follow_up(True), _pit_follow_up(False),
                           "轮胎磨损还是偏高。请进维修区。", "逐帧运行策略与语音，胎耗77%至80%；移除已知首停窗口时使用普通建议。", "主动播报")


@patch.dict(os.environ, {"ASURADA_PERSONALITY_ENABLED":"1", "ASURADA_HUMOR_ENABLED":"1", "ASURADA_PERSONALITY_LLM_MODE":"disabled"})
def replay_cases():
    return dict((*_telemetry(), *_scheduled(), *_legacy_social()))


if __name__ == "__main__":
    checked = replay_cases()
    failures = {k:r for k,r in checked.items() if not (r["positive"] and r["negative"])}
    print(f"{len(checked)} existing cards; {len(failures)} failures", failures or "")
    raise SystemExit(bool(failures))
