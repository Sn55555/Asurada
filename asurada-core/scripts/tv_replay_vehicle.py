"""Replay reviewed vehicle cards through the actual voice turn and broadcast entries."""

import os
from copy import deepcopy
from dataclasses import replace
from unittest.mock import patch

from asurada.models import StrategyDecision
from asurada.packet_snapshot import CaptureSnapshotAssembler
from asurada.output import ConsoleVoiceOutput
from asurada.voice_input import VoiceInputCoordinator
from asurada.wake_word import WakeWordGate
from personality_acceptance_regression import low_load_state
from phase3_voice_input_regression import _make_turn
from phase3_voice_regression import FakeSpeechBackend

def _frame(**raw):
    state = low_load_state()
    state.personality = replace(state.personality, opportunity=None, event_id=None, opportunity_age_s=None)
    state.raw.update(
        throttle=.72, brake=0., steer=0., rpm=10000, result_status=2, pit_status_code=0,
        marshal_zone_flag=0, tyres_damage_pct=[0] * 4, brakes_damage_pct=[0] * 4,
        tyres_wear_pct=[8] * 4, tyre_blisters_pct=[0] * 4, floor_damage_pct=0, diffuser_damage_pct=0,
        sidepod_damage_pct=0, gearbox_damage_pct=0, engine_damage_pct=0,
        wing_damage_pct=dict(front_left=0, front_right=0, rear=0),
        engine_components_damage_pct=dict(mguh=0, energy_store=0, control_electronics=0, ice=0, mguk=0, turbo_charger=0),
        engine_blown=False, engine_seized=False, drs_fault=False, ers_fault=False,
        fuel_capacity=100., fuel_in_tank=27., wheel_slip_ratio=[.01] * 4,
        ers_store_energy=2_000_000., ers_deploy_mode=1, drs_open=False,
    )
    state.raw.update(raw)
    state.player.tyre.wear_pct = 8
    state.player.tyre.age_laps = 5
    state.player.pit_status = "NONE"
    return state


def _traffic(*, rear=False, pair=False, lapped=False):
    state = _frame()
    state.track = "Miami"
    state.player.speed_kph, state.player.lap_distance_m = 180, 2000
    direction = -1 if rear else 1
    state.rivals = [
        replace(state.player, car_index=i, name=name,
                position=state.player.position + (i if (rear or lapped) else -i),
                lap=state.player.lap - int(lapped), lap_distance_m=2000 + direction * distance,
                speed_kph=216 if rear else 144, pit_status="NONE")
        for i, (name, distance) in enumerate((("Norris", 40), ("Piastri", 60))[:2 if pair else 1], 1)
    ]
    return state


def _speak(state, text, proactive=False):
    out = ConsoleVoiceOutput(backend=FakeSpeechBackend())
    try:
        if proactive:
            out.emit(StrategyDecision([]), state=state, render=False)
        else:
            coordinator = VoiceInputCoordinator(wake_word_gate=WakeWordGate(enabled=True), enable_llm_sidecar=False)
            turn = _make_turn("阿斯拉达，" + text + "？")
            coordinator.process_completed_turn(state=state, turn=turn, voice_output=out, render=False)
        job = out.backend._handles[-1]["job"] if out.backend._handles else {}
        meta = job.get("metadata", {})
        return meta.get("tv_dialogue_id"), job.get("speak_text", ""), meta.get("tv_dialogue_ja", ""), job.get("action_code")
    finally:
        out.shutdown()


def replay_cases():
    with patch.dict(os.environ, {"ASURADA_PERSONALITY_ENABLED": "1"}):
        return _run()


def _run():
    cases = {}

    def check(suffix, question, expected, before, after, evidence, *, proactive=False, negative_question=None):
        card = "tv" + suffix
        observed, spoken, japanese, action = _speak(before, question, proactive)
        other = _speak(after, negative_question or question, proactive)[0]
        result = dict(channel="主动播报" if proactive else "我问它答", utterance=question,
                      expected=expected, observed_id=observed, spoken=spoken, japanese=japanese,
                      positive=observed == card and spoken == expected and bool(japanese),
                      negative=other != card, negative_id=other, action_code=action, evidence=evidence)
        if card not in cases:
            cases[card] = {**result, "checks": []}
        cases[card]["checks"].append(result)
        cases[card]["positive"] &= result["positive"]
        cases[card]["negative"] &= result["negative"]

    def raw_case(suffix, question, expected, yes, no, note):
        check(suffix, question, expected, _frame(**yes), _frame(**{**yes, **no}), "构造遥测。" + note)

    raw_case("03-092973", "引擎状态怎么样", "引擎在硬撑。", {"engine_damage_pct": 75}, {"rpm": 0}, "引擎75%损伤且仍运转；反例停机。")
    raw_case("23-068089", "引擎状态怎么样", "引擎状态良好。", {}, {"engine_damage_pct": 12}, "全套引擎部件零损伤，转速一万；反例有受损。")
    raw_case("05-026188", "传动系统损伤严重吗", "传动系统吃了不少苦头。变速箱损伤 52%。",
             {"gearbox_damage_pct": 52}, {"gearbox_damage_pct": 1}, "变速箱已受损52%；反例轻微。")
    for suffix, gap, expected in (("11-062745",31.2,"目前差31.2秒。"),("30-109478",155,"相差2分35秒。")):
        raw_case(suffix, "离第一名差多少", expected, {"official_delta_to_race_leader_s":gap},
                 {"official_delta_to_race_leader_s":None}, "只读比赛官方领跑差；反例缺值。")
    raw_case("11-120716", "做个车损检查", "损伤检查结束。底板损伤 35%。", {"floor_damage_pct":35},
             {"floor_damage_pct":0}, "选择有损伤读数的结构件；反例零损伤。")
    raw_case("26-067808", "做个车损检查", "损伤检查结束。未发现受损。", {}, {"engine_components_damage_pct":{}}, "完整车损检查；反例引擎部件读数缺失。")
    raw_case("35-105478", "刚才碰了一下，车有事吗", "检查各部位的损伤。右前翼损伤 30%。",
             {"wing_damage_pct":dict(front_left=0, front_right=30, rear=0)},
             {"wing_damage_pct":dict(front_left=0, front_right=0, rear=0)},
             "车手自述接触，只报告实测的右前翼损伤；反例同一句在前翼和整车读数完好时走无损答句。")
    for suffix, speed, expected in (("31-086147",0,"无法行驶。无法行驶。"),("11-121115",100,"无法继续比赛。")):
        state = _frame(engine_blown=True, result_status=4)
        state.player.speed_kph=speed
        neg=deepcopy(state); neg.raw["result_status"]=2
        check(suffix,"我们还能继续比赛吗",expected,state,neg,"构造引擎爆缸且正式DNF，车速区分停车与滑行；反例尚在比赛。")

    state = _traffic(rear=True, pair=True)
    neg=deepcopy(state);neg.rivals.pop()
    check("11-095580","后面两辆车离我多远","Norris 在车后 40 米，Piastri 在车后 60 米。",state,neg,"构造两辆同圈车的赛道里程差，反例仅一辆。")
    state = _traffic()
    neg=deepcopy(state);neg.rivals[0].speed_kph=180
    check("16-094342","按现在的速度多久能追上前车","速度不变，大约 4.0 秒后接近 Norris。", state,neg,"构造迈阿密直道，距离40米、速度差36km/h；反例等速。")
    state = _traffic(pair=True, lapped=True)
    neg=deepcopy(state);neg.rivals[0].lap+=1
    for proactive in (False,True):
        check("18-101971","前面有几辆被套圈的车" if not proactive else "绿旗直道，前面两辆车都落后一圈",
              "前面有两辆落后一圈的赛车。",state,neg,"构造两辆靠前、慢一圈的车；反例其中一车同圈。",proactive=proactive)
    state=_traffic(rear=True)
    neg=deepcopy(state);neg.rivals[0].speed_kph=180
    check("18-114467","直道，后车以36km/h的速度差逼近","第4名从后方快速逼近。",state,neg,"构造已确认第四名、同直道、约4秒合拢；反例等速。",proactive=True)
    check("30-120524","后车追得快吗","后方的 Norris 正在快速逼近。",state,neg,"构造同一直道、同圈后车逼近，实报车手；反例等速。")
    raw_case("23-066102","车身现在稳吗","车身目前稳定。",{},{"wheel_slip_ratio":[.4]*4},"运动判定稳定且四轮滑移低；反例明显滑移。")
    raw_case("24-041567","车身损伤严重吗","车身多处已经损坏。左前翼、右前翼、尾翼、底板。",
             {"wing_damage_pct":dict(front_left=55,front_right=53,rear=75),"floor_damage_pct":62},
             {"floor_damage_pct":0},"四个结构部位均损伤过半；反例不足四处。")
    raw_case("33-054211","会下雨吗","5 分钟后的预报，下雨的概率很低，10%。",
             {"tv_rain_next_10m":[5,10,1]}, {"tv_rain_next_10m":[5,75,4]},"当前晴、近期预报低降雨；反例大雨75%。")
    raw_case("19-028787","赛车的机械状态怎么样","已检查的机械部件，状态良好。",{},
             {"engine_blown":True},"检查到的机械部件完整且零损伤；反例引擎损坏。")
    raw_case("02-024675", "全车自检通过了吗", "已检查的部位和故障项，全部通过。", {}, {"drs_fault": True},
             "只答已知车损和故障项目；反例DRS有故障。")
    state = _traffic()
    state.player.lap_distance_m = 350
    state.rivals[0].lap_distance_m = 370
    neg = deepcopy(state)
    neg.rivals = []
    check("33-113539", "跟前车并排进弯会碰到吗", "危险。最坏的情况会和前车发生接触。", state, neg,
          "迈阿密第一弯，距弯心 70 米，同圈前车在 20 米外；反例同一位置只有本车。")
    check("34-080664", "前车跑得不稳是故障吗", "尚未确认有故障。", state, neg,
          "驾驶员报告对手不稳，只回答目前无法确诊；反例没有前车。")

    # Simulate the decoded packet time series, not a standalone call to the text selector.
    def edge(state, kind, *, change=True):
        assembler = CaptureSnapshotAssembler()
        current = dict(engine=False, body=False, terminal=False, rain=False)
        for at, active in ((99., not change), (99.5, True), (100., True)):
            current[kind] = active
            state.raw["tv_vehicle_edges"] = assembler._tv_vehicle_edges(state.session_uid, at, **current)
        return state

    for suffix, kind, text, state, note in (
        ("03-092973", "engine", "引擎在硬撑。", _frame(engine_damage_pct=72), "引擎受损跨过60%且仍在运转"),
        ("24-041567", "body", "车身多处已经损坏。", _frame(wing_damage_pct=dict(front_left=55,front_right=53,rear=75),floor_damage_pct=62),
         "车身六个结构件中四处由轻伤转入至少50%损伤"),
        ("11-121115", "terminal", "无法继续比赛。", _frame(result_status=4,engine_blown=True), "引擎爆缸且正式DNF，赛车还在滑行"),
        ("31-086147", "terminal", "无法行驶。无法行驶。", _frame(result_status=4,engine_seized=True), "正式DNF且引擎卡死，车已停下"),
    ):
        if suffix == "31-086147":
            state.player.speed_kph=0
        check(suffix, note, text, edge(deepcopy(state),kind), edge(deepcopy(state),kind,change=False),
              "构造连续解码帧，状态越过门槛且连续确认；反例从首次观察起已经如此。", proactive=True)
    off = _frame(wheel_surface_type=[4,4,7,7])
    asm = CaptureSnapshotAssembler()
    for at in range(93,101):
        off.raw["tv_vehicle_edges"] = asm._tv_vehicle_edges(
            off.session_uid, at, engine=False,body=False,terminal=False,rain=False,unpaved=at>93)
    neg=deepcopy(off)
    neg.raw["wheel_surface_type"][0]=0
    check("16-075686","我冲出赛道多久了","四轮驶离铺装路面已经 6 秒。", off,neg,
          "构造连续四轮砂石或草地六秒，反例一轮已回铺装路面；不声称还能赶上比赛。")
    return cases

def replay_temperature_case():
    """The social review owns the source card; the vehicle router reads track air."""
    with patch.dict(os.environ, {"ASURADA_PERSONALITY_ENABLED": "1"}):
        question = "赛道现在的环境气温是多少度"
        state = _frame(air_temperature_c=9, track_temperature_c=25)
        observed, spoken, japanese, action = _speak(state, question)
        changed = _frame(air_temperature_c=24, track_temperature_c=9)
        updated_id, updated, updated_ja, _ = _speak(changed, question)
        missing_id = _speak(_frame(track_temperature_c=9), question)[0]
        wrong = [_speak(state, other)[0] for other in ("房间温度是多少", "赛道路温是多少", "多少度")]
        return dict(utterance=question, spoken=spoken, japanese=japanese, observed_id=observed,
                    positive=(observed == updated_id == "tv35-107110" and spoken == "目前气温是摄氏九度。"
                              and japanese == "現在気温、摂氏九度。" and updated == "目前气温是摄氏24度。"
                              and updated_ja == "現在気温、摂氏24度。"),
                    negative=all(card != "tv35-107110" for card in [missing_id, *wrong]),
                    channel="我问它答", action_code=action,
                    evidence="构造游戏赛道气温9℃、路面25℃，只取原卡第一句；再将气温改为24℃，中日实答随即改变。缺气温、仅路温、室温及无指代问法均未命中。")
