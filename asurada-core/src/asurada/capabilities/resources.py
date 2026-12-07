from __future__ import annotations

import re

from ..wheel_telemetry import tyre_damage_report, tyre_damage_values, tyre_wear_report
from ..response_composer import (
    Any,
    SessionState,
    StrategyMessage,
    _tyre_wear_outlook,
    assess_domain,
    assess_fuel,
    render_summary_answer,
    render_verdict_with_numbers,
)


def fuel_query_words(state, question, language="zh"):
    fuel = assess_fuel(state)
    if re.search(r"公斤|千克|油箱(?:里)?(?:还)?(?:剩|有)多少|(?:还)?剩多少(?:燃油|油)(?!能|可|够)", question):
        if fuel.fuel_kg is None:
            return "没有油箱存量读数。" if language == "zh" else "タンクの燃料量は確認できない。"
        return (f"油箱里还有 {fuel.fuel_kg:.1f} 公斤。" if language == "zh"
                else f"タンクには{fuel.fuel_kg:.1f}キロ残っている。")
    duration_question = re.search(r"(?:还)?能(?:再)?跑(?:几|多少)圈|还剩(?:多少|几)圈油", question)
    if duration_question and fuel.estimated_fuel_laps is not None:
        if fuel.pace_source == "recent_three_laps":
            basis = "照最近三圈的用油" if language == "zh" else "直近3周の消費量なら"
        else:
            basis = "照这段的平均用油" if language == "zh" else "ここまでの平均消費量なら"
        return (f"{basis}，还能跑 {fuel.estimated_fuel_laps:.1f} 圈。" if language == "zh"
                else f"{basis}、あと{fuel.estimated_fuel_laps:.1f}周走れる。")
    return fuel.describe(language)


def _handle_fuel_status(
    *,
    state: SessionState,
    query_kind: str,
    primary_message: StrategyMessage | None = None,
    schema_metadata: dict[str, Any] | None = None,
) -> tuple[str, str]:
    question = str((schema_metadata or {}).get("query_text") or "")
    return fuel_query_words(state, question), "QUERY_FUEL_STATUS"



def _handle_tyre_status(
    *,
    state: SessionState,
    query_kind: str,
    primary_message: StrategyMessage | None = None,
    schema_metadata: dict[str, Any] | None = None,
) -> tuple[str, str]:
    tyre = state.player.tyre
    question = str((schema_metadata or {}).get("query_text") or "")
    if any(word in question for word in ("损伤", "受损", "损坏", "坏了")):
        answer = tyre_damage_report(state.raw.get("tyres_damage_pct"), state.raw.get("tyres_wear_pct"))
        return answer, "QUERY_TYRE_STATUS"
    tyre_state = assess_domain(state).labels.tyre_state
    if tyre_state == "unavailable":
        return (render_summary_answer("轮胎磨损数据不可用，暂不能判断轮胎状态。"), "QUERY_TYRE_STATUS")
    wear = tyre_damage_values(state.raw.get("tyres_wear_pct"))
    report = tyre_wear_report(tyre, wear)
    if tyre_state == "box_now":
        report += "轮胎磨损已经偏高。"
    elif tyre_state == "manage":
        report += "轮胎处在中段磨损。"
    return report, "QUERY_TYRE_STATUS"




def _handle_ers_status(
    *,
    state: SessionState,
    query_kind: str,
    primary_message: StrategyMessage | None = None,
    schema_metadata: dict[str, Any] | None = None,
) -> tuple[str, str]:
    ers_pct = state.player.ers_pct
    if assess_domain(state).labels.ers_state == "unavailable":
        return (render_summary_answer("ERS 数据不可用，暂不能判断剩余电量。"), "QUERY_ERS_STATUS")
    if assess_domain(state).labels.ers_state == "low":
        verdict = "ERS 已经偏低。"
    else:
        verdict = "ERS 余量暂不紧张。"
    return (
        render_verdict_with_numbers(verdict, f"当前剩余 {ers_pct:.1f}%。"),
        "QUERY_ERS_STATUS",
    )


_ERS_DEPLOY_READINGS = {
    0: ("ERS 当前未选部署模式。", "ERSのデプロイモードはオフだ。"),
    1: ("ERS 当前是中等部署。", "ERSはミディアムモードだ。"),
    2: ("ERS 当前是热圈模式。", "ERSはホットラップモードだ。"),
    3: ("ERS 已选超车模式。", "ERSはオーバーテイクモードだ。"),
    None: ("没有收到有效的 ERS 部署模式。", "ERSのデプロイモードを確認できない。"),
}
_ERS_DISCHARGE_UNAVAILABLE = ("没有电池瞬时放电功率的读数。", "バッテリーの瞬間放電電力は取得できない。")


def ers_deploy_question(text):
    text = re.sub(r"[\s，。！？、,.!?]", "", text.upper()).removeprefix("阿斯拉达")
    if re.fullmatch(r"(?:(?:现在|当前))?(?:ERS(?:电池)?|储能电池|电池)(?:现在|当前|此刻)?"
                    r"(?:是不是还?在放电|(?:还在|正在|在)放电吗|(?:的)?(?:瞬时|瞬间)放电功率(?:是)?多少)(?:呢|啊)?", text):
        return "ers_discharge_status"
    prefix = r"(?:我|我们)?(?:(?:现在|当前)的?)?"
    overtake = r"(?:ERS的?)?(?:超车模式|超车部署)"
    mode = r"ERS的?(?:部署模式|部署档位|部署挡位|部署|模式)"
    selected = r"(?:启动|开启|打开|开|关|关闭|选上|选中|启用)(?:了)?(?:吗|没|没有)"
    which = r"(?:哪(?:一)?(?:档|挡|种|个)|什么)(?:部署)?(?:模式|档位|挡位)?"
    expressions = (
        rf"(?:{overtake}|{mode})(?:现在|当前)?(?:{selected}|是在?(?:用|开)吗|在工作吗|是{which})",
        rf"(?:是|选的是|用的是|开的是){overtake}吗",
        rf"(?:ERS)?(?:已经)?(?:切到|切成|换到|选了){overtake}(?:了)?吗",
        rf"ERS(?:现在|当前)?(?:用的|选的|选了|是)?(?:什么|哪种)(?:部署)?模式",
    )
    if any(re.fullmatch(prefix + expr + r"(?:呢|啊)?", text) for expr in expressions):
        return "ers_deploy_mode"
    return None


def _ers_deploy_reading(mode, fault):
    words = _ERS_DEPLOY_READINGS.get(mode) if type(mode) is int else None
    zh, ja = words or _ERS_DEPLOY_READINGS[None]
    if fault is True:
        return zh + "ERS 报告故障。", ja + "ERSに異常が報告されている。"
    return zh, ja


def ers_deploy_phrases():
    for mode in _ERS_DEPLOY_READINGS:
        for fault in (False, True):
            yield "ers", *_ers_deploy_reading(mode, fault)
    yield "ers", *_ERS_DISCHARGE_UNAVAILABLE


def _handle_ers_deploy_mode(*, state, query_kind, primary_message=None, schema_metadata=None):
    if query_kind == "ers_discharge_status":
        return _ERS_DISCHARGE_UNAVAILABLE[0], "QUERY_ERS_DISCHARGE_STATUS"
    zh, _ = _ers_deploy_reading(state.raw.get("ers_deploy_mode"), state.raw.get("ers_fault"))
    return zh, "QUERY_ERS_DEPLOY_MODE"



def _handle_tyre_wear_outlook(
    *,
    state: SessionState,
    query_kind: str,
    primary_message: StrategyMessage | None = None,
    schema_metadata: dict[str, Any] | None = None,
) -> tuple[str, str]:
    detail = _tyre_wear_outlook(state, primary_message)
    return (render_summary_answer(detail), "QUERY_TYRE_WEAR_OUTLOOK")



def _handle_tyre_management_advice(
    *,
    state: SessionState,
    query_kind: str,
    primary_message: StrategyMessage | None = None,
    schema_metadata: dict[str, Any] | None = None,
) -> tuple[str, str]:
    tyre_wear = state.player.tyre.wear_pct
    tyre_state = assess_domain(state).labels.tyre_state
    if tyre_state == "unavailable":
        return (render_summary_answer("轮胎磨损数据不可用，暂不能给出保胎判断。"), "QUERY_TYRE_MANAGEMENT_ADVICE")
    if assess_domain(state).labels.tyre_state in {"manage", "box_now"}:
        detail = f"现在要开始保胎，当前磨损已经到 {tyre_wear:.1f}%。"
    elif primary_message is not None and primary_message.code == "DEFEND_WINDOW":
        detail = "现在先以防守优先，不建议为了保胎牺牲掉直接防守窗口。"
    else:
        detail = f"现在不用明显保胎，当前磨损 {tyre_wear:.1f}%，更适合先稳住正常节奏。"
    return (render_summary_answer(detail), "QUERY_TYRE_MANAGEMENT_ADVICE")



def _handle_fuel_management_advice(
    *,
    state: SessionState,
    query_kind: str,
    primary_message: StrategyMessage | None = None,
    schema_metadata: dict[str, Any] | None = None,
) -> tuple[str, str]:
    return fuel_query_words(state, ""), "QUERY_FUEL_MANAGEMENT_ADVICE"
