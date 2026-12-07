"""Replay each driving card through regular voice input/output with a positive and a counterexample."""

import json
import os
from unittest.mock import patch
from copy import deepcopy
from dataclasses import replace
from functools import lru_cache
from itertools import islice
from pathlib import Path

from asurada.decode import decode_snapshot
from asurada.output import ConsoleVoiceOutput
from asurada.wheel_telemetry import TYRE_DAMAGE, tyre_alert
from asurada.voice_input import VoiceInputCoordinator
from asurada.wake_word import WakeWordGate
from personality_acceptance_regression import low_load_state
from phase3_voice_input_regression import _make_turn
from phase3_voice_regression import FakeSpeechBackend, make_strategy_decision
from regression_support import runtime_clock


# Independent test inputs. The state fixture describes the situation, not a requested card ID.
QUESTIONS = """
01-111815 body 底板都伤成这样还能推吗
02-112777 teach 出弯车轮空转怎么给油
02-113055 teach 猛踩油门为什么反而车尾会甩
02-113808 first_opener 前面是哪个弯
02-113942 s_bend 接下来是什么弯
02-117119 second 前方是几号弯
03-058611 gear 这个弯还要再降一挡吗
03-092601 teach 不看转速表怎么判断该升挡
03-105350 wet 路面现在好跑吗
04-047984 teach 我总是升挡太早怎么办
06-058077 teach 出弯车轮空转该怎么选挡
06-058490 teach 修正方向时方向盘怎么打
07-078035 teach 我一紧张肩膀僵了，方向就打不顺
07-096579 early 开局就掉位置了还有机会吗
08-089356 teach 什么是尾流跟车
11-060554 teach 制动系统过热了怎么办
11-061322 teach 刹车过热了还能继续推吗
11-080420 hairpin 下一个是什么弯
12-017018 engine_failed 引擎真的坏了吗
16-110589 last 快到终点了能松口气吗
18-100093 wet 水雾太大了看不清前车
18-108100 teach 防守时什么时候可以守内线
19-091339 teach 紧跟前车过弯为什么会推头
20-026435 teach 降挡时转速太高怎么办
23-066285 sc 安全车出来了要贴着前车吗
25-108123 engine_worn 引擎已经受损了，还要推吗
26-063612 yellow 黄旗区里还能加速吗
26-063792 teach 反复重压高路肩会伤车吗
28-084142 severe_tyre 轮胎伤成这样要不要进站
28-121846 teach 出弯为什么要边回方向边给油
33-080543 first_later 接下来是第几弯
34-021323 straight 这段直道还剩多少米
34-023800 teach 刹车点只凭目测行吗
34-081126 teach 进弯时想从内线超车线路怎么选
34-091070 teach 刹车点提示能用声音提醒我吗
35-036618 yellow 黄旗区里还能超车吗
36-073858 braking 已经到参考刹车区了吗
36-107702 teach 过弯时方向盘要注意什么
36-111173 teach 气温和路面温度同时上升对轮胎有什么影响
06-112689 miami_r40 下个弯半径大概多少
13-028368 miami_right_angle 前面这个弯大约转多少度
14-032551 miami_rising_left 前方这个弯是上坡还是下坡
16-093384 miami_r42 下个弯半径多大
16-094009 miami_l28 前面这个弯半径是多少
18-101780 miami_fast_left 前面这个弯是左弯还是右弯
18-107859 miami_l65 前方弯半径大概多少
34-104998 miami_l36 下个弯半径多少
35-071470 miami_left_downshift 下个弯往哪边，要降挡吗
35-071769 hairpin_exit 出了这个发夹弯接哪一段
36-073426 miami_second_right 后面那个弯半径大概多少
"""

# Independently state what would answer each driver's question. The near-miss
# asks about the same subject but requests a different fact or action.
ANSWER_CHECKS = """
01-111815 受损/减速|底板到底伤了多少
02-112777 收一点油/再慢慢加油|出弯车轮空转该怎么选挡
02-113055 空转|猛踩油门为什么发动机过热
02-113808 第一弯|一号弯应该挂几挡
02-113942 S弯|前面是几号弯
02-117119 第二弯|二号弯该用几挡
03-058611 降一挡|这个弯到底挂几挡
03-092601 引擎的声音|现在该升挡了吗
03-105350 路面状况/小心|现在路温多少
04-047984 转速/再升挡|我升挡太晚了怎么办
06-058077 高一挡|出弯车轮空转怎么给油
06-058490 小幅度微调|修方向时该加油吗
07-078035 放松肩膀|我想调方向盘的转向比
07-096579 比赛还长|开局我到底掉了几个位置
08-089356 低阻/空气阻力|现在离前车还差多远才能吃到尾流
11-060554 减速|制动系统过热了吗
11-061322 刹车会出问题/减速|哪个轮的刹车过热了
11-080420 发夹弯|下一个是几号弯
12-017018 引擎已经损坏|引擎为什么坏了
16-110589 比赛还没结束|到终点还剩几圈
18-100093 前车/把车距拉开|前车现在离我多少米
18-108100 提前选线/留出空间|后车现在是在抢内线吗
19-091339 乱流/抓地力会下降|是前翼坏了才推头吗
20-026435 降低引擎转速/超转|现在引擎转速是多少
23-066285 保持车距|安全车带队时我和前车差几秒
25-108123 引擎已经受损/放慢速度|引擎损伤多少
26-063612 放慢速度|这里为什么有黄旗
26-063792 车身会受损|刚才压路肩已经伤车了吗
28-084142 严重受损/进维修区|这套胎还能跑几圈
28-121846 转弯和加速/回正|刚才那个弯我油门开早了吗
33-080543 第一弯|第一弯应该挂几挡
34-021323 米|这条直道有多长
34-023800 看错距离/固定的刹车标记|下个弯刹车点在哪里
34-081126 内线还有空间/保持内线|下个弯能超过前车吗
34-091070 打开提示/语音指示|你刚才为什么没报刹车点
35-036618 黄旗/禁止超车|什么时候撤黄旗
36-073858 已经到参考刹车区|这个刹车区有多长
36-107702 平顺|刚才那个弯我转向打多了吗
36-111173 轮胎起泡|现在哪只轮胎在起泡
06-112689 四十米|这个弯的宽度多少
13-028368 九十度|下个弯半径多少
14-032551 上坡|这个弯的倾角是多少度
16-093384 四十二米|这个弯的宽度多少
16-094009 三十米|这个弯的宽度多少
18-101780 左弯|这个弯有多长
18-107859 六十五米|这个弯的宽度多少
34-104998 三十五米|这个弯的宽度多少
35-071470 左弯/降一挡|这个弯出口要升几挡
35-071769 后直道|这个发夹弯是几号弯
36-073426 右弯/四十五米|前面两个弯里第一个半径多少
"""

ARCHIVE = Path(__file__).resolve().parents[2] / "output/live-telemetry-20261123-004337"
ARCHIVE_FRAMES = {
    "teach": ("010414", 1), "early": ("004850", 73), "straight": ("004850", 17),
    "braking_approach": ("004850", 105), "braking": ("004850", 129), "gear": ("004850", 140),
    "yellow": ("005448", 145), "pit": ("005915", 97), "last": ("013557", 177),
}
ARCHIVE_FRAMES.update({
    "miami_r40": ("005039",208), "miami_right_angle": ("005039",208),
    "miami_fast_left": ("005107",65), "miami_left_downshift": ("005011",31),
    "miami_l36": ("005135",72), "miami_r42": ("005135",169), "miami_rising_left": ("005135",213),
    "miami_l65": ("005135",213), "miami_second_right": ("005135",213), "miami_l28": ("005202",145),
})
ARCHIVE_ALERTS = {"13-028368":("010904",259), "18-101780":("005942",150),
                  "34-104998":("010010",177), "16-094009":("010414",44)}
CORNERS = {"first_opener": ("Austria", 110., 150.), "first_later": ("Austria", 110., 150.),
           "second": ("Suzuka", 740., 80.), "s_bend": ("Suzuka", 960., 152.),
           "hairpin": ("Suzuka", 3000., 150.)}


@lru_cache(maxsize=None)
def _archive_frame(time, line):
    path = ARCHIVE / f"session_log.20261123_{time}.jsonl"
    with path.open() as stream:
        state = decode_snapshot(json.loads(next(islice(stream, line - 1, line))))
    return state, f"迈阿密实录 {path.name} 行{line} 第{state.lap_number}圈"


def _fixture(kind):
    if kind in ARCHIVE_FRAMES and ARCHIVE.exists():
        st, description = _archive_frame(*ARCHIVE_FRAMES[kind])
        return deepcopy(st), description
    state = low_load_state()
    state.raw.update(marshal_zone_flag=0, current_lap_invalid=False)
    state.player.lap_distance_m = 220.
    if kind.startswith("miami_"):
        state.track = "Miami"
        state.player.speed_kph = 110.
        state.player.lap_distance_m = {
            "miami_r40":260., "miami_right_angle":260., "miami_fast_left":1030.,
            "miami_left_downshift":3060., "miami_l36":3020., "miami_r42":3180.,
            "miami_rising_left":3330., "miami_l65":3330., "miami_second_right":3330.,
            "miami_l28":4750.,
        }[kind]
        state.raw["gear"] = 3 if kind == "miami_left_downshift" else 4
    elif kind == "hairpin_exit":
        state.track, state.player.lap_distance_m, state.player.speed_kph = "Austria", 1000., 160.
    elif kind in CORNERS:
        state.track, state.player.lap_distance_m, state.player.speed_kph = CORNERS[kind]
        state.lap_number = state.player.lap = 1 if kind == "first_opener" else 3
    elif kind == "wet":
        state.weather = "HeavyRain"
    elif kind == "body":
        state.raw["floor_damage_pct"] = 82
    elif kind == "engine_failed":
        state.raw["engine_blown"] = True
    elif kind == "engine_worn":
        state.raw.update(engine_damage_pct=75, engine_blown=False, engine_seized=False)
    elif kind == "severe_tyre":
        state.raw.update(tyres_damage_pct=[12, 15, 89, 11], tyres_wear_pct=[12., 15., 37., 11.])
    elif kind == "sc":
        state.safety_car = "FULL"
    elif kind == "pit":
        state.raw.update(pit_status_code=1, pit_lane_timer_active=True)
    elif kind == "yellow":
        state.raw["marshal_zone_flag"] = 3
    elif kind == "early":
        state.lap_number = state.player.lap = 1
    elif kind == "last":
        state.lap_number = state.player.lap = state.total_laps
    elif kind in {"gear", "braking", "straight", "braking_approach"}:
        state.track = "Miami"
        state.player.lap_distance_m = {"gear": 320., "braking": 290., "straight": 60., "braking_approach": 100.}[kind]
        state.raw["gear"] = 3 if kind == "gear" else 4
        state.player.speed_kph = 150.
    descriptions = {
        "wet": "大雨", "body": "底板损伤82%", "engine_worn": "引擎损伤75%，仍在运转",
        "engine_failed": "引擎爆缸标记真", "severe_tyre": "左前损伤89%，磨损37%",
        "sc": "实体安全车带队"}
    detail = (f"{state.track} 圈距{state.player.lap_distance_m:g}m，{state.player.speed_kph:g}km/h"
              if kind in CORNERS else descriptions.get(kind, kind))
    return state, f"构造赛况，{detail}"


def _negative(kind, state):
    st = deepcopy(state)
    if kind.startswith("miami_") or kind == "hairpin_exit" or kind in CORNERS or kind in {"gear", "braking", "straight", "braking_approach"}:
        st.player.lap_distance_m = None
    elif kind == "wet":
        st.weather = "Clear"
    elif kind == "early":
        st.lap_number = st.total_laps
    elif kind == "last":
        st.lap_number = 2
    elif kind == "sc":
        st.safety_car = "NONE"
    elif kind == "yellow":
        st.raw["marshal_zone_flag"] = 0
    elif kind == "body":
        st.raw["floor_damage_pct"] = 0
    elif kind == "severe_tyre":
        st.raw["tyres_damage_pct"] = [15, 15, 15, 15]
    elif kind == "engine_worn":
        st.raw["engine_damage_pct"] = 10
    elif kind == "engine_failed":
        st.raw["engine_blown"] = False
    elif kind == "pit":
        st.raw.update(pit_status_code=0, pit_lane_timer_active=False)
    return st


def _ask(state, question, turn_id):
    output = ConsoleVoiceOutput(backend=FakeSpeechBackend())
    coordinator = VoiceInputCoordinator(wake_word_gate=WakeWordGate(enabled=True), enable_llm_sidecar=False)
    turn = replace(_make_turn("阿斯拉达，" + question + "？"), turn_id=turn_id,
                   started_at_ms=state.source_timestamp_ms-500, ended_at_ms=state.source_timestamp_ms)
    try:
        result = runtime_clock(state.source_timestamp_ms)(coordinator.process_completed_turn)(
            state=state, turn=turn, voice_output=output, render=False)
        event = (result.output_debug or {}).get("output_lifecycle", {}).get("event", {})
        return output.backend._handles[-1]["job"] if event.get("event_type") == "start" and output.backend._handles else {}
    finally:
        output.shutdown()


def _announce(state, code="NONE"):
    output = ConsoleVoiceOutput(backend=FakeSpeechBackend())
    alert = tyre_alert(state.raw.get("tyres_damage_pct"), state.raw.get("tyres_wear_pct"))
    title = alert[1] if code == TYRE_DAMAGE and alert else "无策略变化"
    decision = make_strategy_decision(state=state, code=code, priority=90 if code == TYRE_DAMAGE else 0,
                                      title=title, detail="")
    decision.debug["arbiter_v2"]["output"]["final_voice_action"].update(code=code, speak_text=title)
    try:
        event = output.emit(decision, state=state, render=False)["event"]
        return output.backend._handles[-1]["job"] if event.get("event_type") == "start" and output.backend._handles else {}
    finally:
        output.shutdown()


def _result(line_id, utterance, event, negative_event, evidence, channel):
    metadata = event.get("metadata") or {}
    actual = metadata.get("tv_dialogue_id")
    return {"channel": channel, "utterance": utterance, "spoken": event.get("speak_text", ""),
            "japanese": metadata.get("tv_dialogue_ja", ""), "observed_id": actual,
            "positive": actual == line_id and event.get("speak_text") == metadata.get("tv_dialogue_zh")
                        and bool(metadata.get("tv_dialogue_ja")),
            "negative": (negative_event.get("metadata") or {}).get("tv_dialogue_id") != line_id,
            "evidence": evidence}


@patch.dict(os.environ, {"ASURADA_PERSONALITY_ENABLED": "1", "ASURADA_PERSONALITY_LLM_MODE": "disabled"})
def replay_cases():
    rows = {}
    criteria = {}
    for entry in ANSWER_CHECKS.strip().splitlines():
        suffix, intent = entry.split(" ", 1)
        concepts, wrong_question = intent.split("|")
        criteria[suffix] = (concepts.split("/"), wrong_question)
    for entry in QUESTIONS.strip().splitlines():
        suffix, kind, question = entry.split(" ", 2)
        line_id = "tv" + suffix
        state, source = _fixture(kind)
        neg = _negative(kind, state)
        concepts, wrong_question = criteria[suffix]
        positive = _ask(state, question, line_id)
        off_topic = _ask(state, wrong_question, line_id + "-intent")
        negative = off_topic if kind == "teach" else _ask(neg, question, line_id + "-state")
        check = _result(line_id, question, positive, negative,
                        source + f"。答句须交代{'、'.join(concepts)}。同一帧改问「{wrong_question}」时不取此卡。", "我问它答")
        check["expected_answer_terms"] = concepts
        check["rejected_question"] = wrong_question
        check["positive"] &= all(text in check["spoken"] for text in concepts)
        check["negative"] &= off_topic.get("metadata", {}).get("tv_dialogue_id") != line_id
        checks = [check]
        if suffix == "06-058077":
            original = "那我要怎么做才能再提高"
            wheelspin, _ = _fixture("body")
            wheelspin.track = "Miami"
            wheelspin.player.lap_distance_m = 870.
            wheelspin.raw.update(floor_damage_pct=0, throttle=.95, wheel_slip_ratio=[.30,.29,.06,.05])
            stable = deepcopy(wheelspin)
            stable.raw["wheel_slip_ratio"] = [.05]*4
            checks.append(_result(line_id, original, _ask(wheelspin, original, line_id + "-original"),
                                  _ask(stable, original, line_id + "-clear"),
                                  "构造赛况，原片前句提问且当前出弯后轮空转；反例恢复抓地。", "我问它答"))
        if kind in CORNERS:
            short = deepcopy(state)
            short.player.lap_distance_m = {"first_opener": 440., "first_later": 440., "s_bend": 1230.,
                                           "second": 840., "hairpin": 3180.}[kind]
            checks.append(_result(line_id, "", _announce(state), _announce(short),
                                  source + "，普通广播调度；反例进入制动点或弯心前短窗口。", "主动播报"))
        elif suffix in ARCHIVE_ALERTS:
            if ARCHIVE.exists():
                active, description = _archive_frame(*ARCHIVE_ALERTS[suffix])
            else:
                active, description = _fixture(kind)
                active.player.lap_distance_m, active.player.speed_kph = {
                    "13-028368": (5279., 252.), "18-101780": (731., 218.),
                    "34-104998": (2635., 307.), "16-094009": (4257., 305.)}[suffix]
                description = "迈阿密参考圈距与速度的离线夹具"
            checks.append(_result(line_id, "", _announce(active), _announce(_negative(kind, active)),
                                  description + "，空闲调度器；反例移除圈距。", "主动播报"))
        elif suffix in {"01-111815", "03-105350", "28-084142", "36-111173"}:
            code = TYRE_DAMAGE if suffix == "28-084142" else "NONE"
            active, quiet = deepcopy(state), deepcopy(neg)
            description = source
            if suffix == "36-111173":
                active, _ = _fixture("body")
                active.raw.update(floor_damage_pct=0, tyre_blisters_pct=[0, 0, 12, 0], num_pit_stops=1)
                quiet = deepcopy(active)
                quiet.raw["tyre_blisters_pct"] = [0, 0, 0, 0]
                description = "起泡夹具，左前轮12%；反例四轮均零。"
            checks.append(_result(line_id, "", _announce(active, code), _announce(quiet, code),
                                  description + "，经普通广播调度。", "主动播报"))
        rows[line_id] = {**checks[0], "checks": checks, "positive": all(c["positive"] for c in checks),
                         "negative": all(c["negative"] for c in checks)}
    pit, source = _fixture("pit")
    pit.raw.update(pit_status_code=1, pit_lane_timer_active=True, pit_speed_limit_kph=80)
    pit.player.speed_kph = 92.
    under_limit = deepcopy(pit)
    under_limit.player.speed_kph = 80.
    line_id = "tv01-087006"
    check = _result(line_id, "", _announce(pit), _announce(under_limit),
                    source + "。分别注入实测车速92及80 km/h、本场限速80 km/h，仅超速时播出。", "主动播报")
    why = "维修区通道为什么要减速"
    bad = _ask(pit, why, line_id + "-explanation")
    check["rejected_question"] = why
    check["negative"] &= bad.get("metadata", {}).get("tv_dialogue_id") != line_id
    check["evidence"] += " 在相同帧问「维修区通道为什么要减速」，此提醒不应作为答句。"
    rows[line_id] = {**check, "checks": [check]}
    return rows


if __name__ == "__main__":
    rows = replay_cases()
    failures = {k:v for k,v in rows.items() if not v["positive"] or not v["negative"]}
    print(json.dumps(failures or {"passed":len(rows)}, ensure_ascii=False, indent=2))
    raise SystemExit(bool(failures))
