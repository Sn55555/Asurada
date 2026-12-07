from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

from .attack_opportunity import attack_target
from .asr_fast import FastIntentResult
from .conversation_context import ConversationContext
from .models import SessionState, StrategyMessage
from .voice_turn import VoiceTurn


@dataclass(frozen=True)
class SemanticIntentResult:
    status: str
    query_kind: str | None
    normalized_query_text: str
    response_style: str
    confidence: float
    reason: str
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def corner_gear_command(text: str) -> str | None:
    spoken = re.sub(r"[\s，。！？、,.!?]", "", text).removeprefix("阿斯拉达").replace("挡位", "档位")
    topic = r"(?:每个弯道|每个弯)?(?:入弯|出弯|弯道)?档位(?:语音)?(?:提示|建议|提醒)?"
    if re.fullmatch(rf"(?:请|帮我)?(?:开启|打开|启动|开){topic}", spoken):
        return "enable_corner_gear_assist"
    if re.fullmatch(rf"(?:请|帮我)?(?:关闭|关掉|取消|关){topic}", spoken):
        return "disable_corner_gear_assist"
    if re.fullmatch(rf"{topic}(?:现在)?(?:开了吗|开着吗|有没有开|还开着吗|状态)", spoken):
        return "corner_gear_assist_status"
    return None


def _race_question(state, text):
    from .capabilities.pit import pit_speed_question
    from .capabilities.resources import ers_deploy_question
    from .capabilities.session import race_incident_question
    from .drs_radio import drs_query_kind, drs_question
    from .tv_race_integration import reviewed_answer

    spoken = re.sub(r"[\s，。！？、,.!?]", "", text).removeprefix("阿斯拉达")
    if re.fullmatch(r"候车(?:呢|是谁|差距(?:多少秒?)?|距离多少|落后多少秒)?", spoken):
        return "rear_gap", "rear_car_homophone"
    if re.fullmatch(r"(?:我们|我)?(?:建议|应该|该|要)?(?:什么时候|哪一?圈|第几圈|几时)(?:该|要|应该)?进站(?:呢|啊|好|合适)?|(?:建议)?进站(?:窗口|圈数)(?:是多少|是什么|是第几圈|呢)?", spoken):
        return "pit_timing", "pit_timing_question"
    if race_incident_question(text):
        return "track_incident", "race_incident_question"
    if drs := drs_question(text):
        return drs_query_kind(drs), "drs_instrument_question"
    if kind := pit_speed_question(text):
        return kind, "pit_speed_question"
    if kind := ers_deploy_question(text):
        return kind, "ers_deploy_question"
    if reviewed_answer(state, text):
        return "tv_race_information", "reviewed_race_question"
    return None


class SemanticNormalizer:
    """Normalize natural language voice input into structured query intents."""

    def normalize(
        self,
        *,
        state: SessionState,
        voice_turn: VoiceTurn,
        fast_intent: FastIntentResult,
        conversation_context: ConversationContext,
        primary_message: StrategyMessage | None = None,
    ) -> SemanticIntentResult:
        transcript_text = fast_intent.transcript_text.strip()
        normalized_text = fast_intent.normalized_text.strip()
        if fast_intent.lane != "control":
            from .drs_radio import own_flap_followup
            question = transcript_text or normalized_text
            question = own_flap_followup(question, conversation_context, state.source_timestamp_ms) or question
            match = _race_question(state, question)
            if match:
                kind, reason = match
                return SemanticIntentResult(
                    status="matched", query_kind=kind, normalized_query_text=question, response_style="structured",
                    confidence=1.0, reason=reason, metadata={"lane": "structured"},
                )
        if fast_intent.status == "matched" and fast_intent.query_kind is not None:
            return SemanticIntentResult(
                status="matched",
                query_kind=fast_intent.query_kind,
                normalized_query_text=transcript_text or normalized_text,
                response_style="structured",
                confidence=fast_intent.confidence,
                reason="fast_intent_matched",
                metadata={
                    "source_query_kind": fast_intent.query_kind,
                    "matched_phrase": fast_intent.matched_phrase,
                    "lane": fast_intent.lane,
                    **self._strategy_target(fast_intent.query_kind, normalized_text, state, conversation_context),
                },
            )

        semantic_query_kind = self._infer_query_kind(
            normalized_text=normalized_text,
            conversation_context=conversation_context,
            primary_message=primary_message,
        )
        if semantic_query_kind is None:
            fallback_text = transcript_text or normalized_text
            if not fallback_text:
                return SemanticIntentResult(
                    status="fallback",
                    query_kind=None,
                    normalized_query_text="",
                    response_style="fallback",
                    confidence=fast_intent.confidence,
                    reason="semantic_unmatched",
                    metadata={
                        "lane": fast_intent.lane,
                        "source_query_kind": fast_intent.query_kind,
                        "context": conversation_context.snapshot(),
                    },
                )
            return SemanticIntentResult(
                status="matched",
                query_kind="open_fallback",
                normalized_query_text=fallback_text,
                response_style="fallback",
                confidence=max(fast_intent.confidence, 0.55),
                reason="open_fallback",
                metadata={
                    "lane": fast_intent.lane,
                    "source_query_kind": fast_intent.query_kind,
                    "domain_hint": self._infer_domain_hint(normalized_text),
                    "context": conversation_context.snapshot(),
                },
            )

        response_style = "explanation" if semantic_query_kind.startswith("why_") else "structured"
        return SemanticIntentResult(
            status="matched",
            query_kind=semantic_query_kind,
            normalized_query_text=transcript_text or normalized_text,
            response_style=response_style,
            confidence=max(fast_intent.confidence, 0.72),
            reason="semantic_normalized",
            metadata={
                "source_query_kind": fast_intent.query_kind,
                "context": conversation_context.snapshot(),
                **self._strategy_target(semantic_query_kind, normalized_text, state, conversation_context),
            },
        )

    def _strategy_target(self, kind, text, state, context):
        if kind not in {"why_not_attack", "why_not_pit"}:
            return {}
        if self._contains_any(text, ("现在呢", "还一样吗", "现在怎么样")):
            previous = context.snapshot().get("last_user_query") or {}
            target = previous.get("metadata", {}).get("strategy_follow_up_target")
            if not previous:
                return {"strategy_follow_up_target": {"ambiguous": True, "observed_at_ms": state.source_timestamp_ms}}
            observed_at_ms = target.get("observed_at_ms") if isinstance(target, dict) else None
            if (type(observed_at_ms) is not int or previous.get("query_kind") != kind
                    or not 0 <= state.source_timestamp_ms - observed_at_ms <= 15_000):
                return {"strategy_follow_up_target": {"expired": True, "observed_at_ms": state.source_timestamp_ms}}
            return {"strategy_follow_up_target": {**target, "follow_up": True}}
        front = attack_target(state) if kind == "why_not_attack" else None
        return {"strategy_follow_up_target": {"front_car_index": front.car_index if front else None,
                                              "observed_at_ms": state.source_timestamp_ms}}

    def _infer_query_kind(
        self,
        *,
        normalized_text: str,
        conversation_context: ConversationContext,
        primary_message: StrategyMessage | None,
    ) -> str | None:
        if not normalized_text:
            return None

        if self._contains_any(normalized_text, ("为什么", "为啥", "怎么会", "怎么不", "为何")):
            if self._contains_any(normalized_text, ("不进攻", "不攻", "不让我进攻", "没让我进攻", "不攻击", "没攻击")):
                return "why_not_attack"
            if self._contains_any(normalized_text, ("进站", "pit", "box", "维修区")):
                return "why_not_pit"
            if self._contains_any(normalized_text, ("防守", "防住")):
                return "why_defend"
            if self._contains_unhandled_topic(normalized_text):
                return None
            if (
                self._contains_any(normalized_text, ("策略", "战术", "当前", "现在", "刚才", "刚刚", "这样", "这个", "那样"))
                and (primary_message is not None or conversation_context.last_strategy_code())
            ):
                code = primary_message.code if primary_message is not None else conversation_context.last_strategy_code()
                if code == "DEFEND_WINDOW":
                    return "why_defend"
                return "why_current_strategy"

        if self._contains_any(normalized_text, ("现在还要进吗", "现在还要进站", "现在还进吗")):
            return "why_not_pit"

        if self._contains_any(normalized_text, ("现在呢", "现在还", "现在怎么样", "还一样吗", "那现在呢")):
            last_query_kind = conversation_context.last_non_control_query_kind()
            if last_query_kind is not None:
                return last_query_kind
            if normalized_text.strip("？?。！!") in {"那现在呢", "现在呢", "还一样吗", "现在怎么样"}:
                return "why_not_attack"

        if self._contains_any(normalized_text, ("那这个风险大吗", "这个风险严重吗", "风险大不大")):
            last_query_kind = conversation_context.last_non_control_query_kind()
            if last_query_kind in {"main_risk_summary", "overall_situation", "attack_or_defend_summary", "next_lap_focus"}:
                return "risk_severity_followup"

        if self._contains_any(normalized_text, ("这个风险多久会变严重", "风险多久会变严重", "这个风险什么时候会更严重")):
            last_query_kind = conversation_context.last_non_control_query_kind()
            if last_query_kind in {"main_risk_summary", "risk_severity_followup", "overall_situation", "attack_or_defend_summary", "next_lap_focus"}:
                return "risk_escalation_timing"
            return "risk_escalation_timing"

        if self._contains_any(normalized_text, ("后车压力会不会自己降下去", "后车压力会不会自己缓解", "后车压力会不会自己掉下去")):
            return "rear_pressure_relief_outlook"

        if self._contains_any(normalized_text, ("那前车呢", "前车呢", "前面呢")):
            return "front_gap"

        if self._contains_any(normalized_text, ("那后车呢", "后车呢", "后面呢", "后方呢")):
            return "rear_gap"

        position_question = normalized_text.removeprefix("阿斯拉达").strip("，。！？,!? ")
        if position_question in (
            "现在第几名", "现在第几", "我第几", "我第几名", "我是第几名", "我现在第几", "我现在第几名",
            "现在排第几", "现在排第几名", "我排第几", "我排第几名", "我现在排第几", "我现在排第几名",
            "我的名次", "我的排名", "我们的名次", "我们第几", "我们现在第几名",
        ):
            return "race_position"

        if self._contains_any(normalized_text, ("前翼", "鼻翼")):
            return "front_wing_damage_status"

        if self._contains_any(normalized_text, ("底板", "地板", "floor", "diffuser", "扩散器")):
            return "floor_damage_status"

        if self._contains_any(normalized_text, ("发动机", "引擎", "engine", "动力单元")):
            return "engine_damage_status"

        if ("胎" in normalized_text and self._contains_any(normalized_text, ("损伤", "损坏", "受损", "坏了"))
                and not self._contains_any(normalized_text, ("进站", "修", "处理", "换胎"))):
            return "tyre_status"

        if self._contains_any(normalized_text, ("车损", "损伤", "损坏", "受损", "坏了吗", "坏了没")):
            if self._contains_any(normalized_text, ("进站", "pit", "box", "修", "处理", "要不要")):
                return "damage_pit_advice"
            return "damage_status"

        if self._contains_any(normalized_text, ("后面", "后方", "后车", "后边")) and self._contains_any(
            normalized_text,
            ("多近", "多远", "贴多近", "差距", "到 drs", "到drs", "追多快"),
        ):
            return "rear_gap"

        if self._contains_any(normalized_text, ("前面", "前方", "前车", "前边")) and self._contains_any(
            normalized_text,
            ("多近", "多远", "贴多近", "差距", "到 drs", "到drs", "追多快"),
        ):
            return "front_gap"

        if self._contains_any(normalized_text, ("前面", "前方", "前车", "前边")) and self._contains_any(
            normalized_text,
            ("有drs", "有没有drs", "能开drs", "drs吗"),
        ):
            return "front_rival_drs_status"

        if self._contains_any(normalized_text, ("后面", "后方", "后车", "后边")) and self._contains_any(
            normalized_text,
            ("有drs", "有没有drs", "到drs", "进drs", "drs吗"),
        ):
            return "rear_rival_drs_status"

        if self._contains_any(normalized_text, ("燃油", "油量", "油")) and self._contains_any(
            normalized_text,
            ("还够", "还能跑", "还剩", "够不够", "够跑", "够到", "够吗", "跑到终点", "要不要省", "紧张",
             "多少公斤", "多少千克", "多少油", "几公斤", "能跑完", "能跑几圈"),
        ):
            return "fuel_status"

        if self._contains_any(normalized_text, ("轮胎", "胎", "胎况")) and self._contains_any(
            normalized_text,
            ("未来几圈", "接下来几圈", "还能撑几圈", "还能撑多久", "会怎么掉", "预计损耗", "掉多快"),
        ):
            return "tyre_wear_outlook"

        if self._contains_any(normalized_text, ("轮胎", "胎", "胎况")) and self._contains_any(
            normalized_text,
            ("状态", "怎么样", "撑得住", "能跑吗", "磨损", "损耗", "胎损", "胎耗", "温度"),
        ):
            return "tyre_status"

        if self._contains_any(normalized_text, ("天气", "下雨", "雨", "路面", "赛道温度", "路况")):
            return "weather_status"

        if self._contains_any(normalized_text, ("处罚", "罚时", "警告", "stop go", "stop-go", "drive through", "穿越维修区")):
            if self._contains_any(normalized_text, ("怎么处理", "处理最好", "最好的处理方式", "怎么办")):
                return "penalty_handling_strategy"
            if self._contains_any(normalized_text, ("进站", "pit", "box", "服刑", "处理")):
                return "pit_penalty_plan"
            return "penalty_status"

        if self._contains_any(normalized_text, ("drs", "尾翼", "开尾翼")):
            return "drs_status"

        if self._contains_any(normalized_text, ("ers", "电量", "电池", "部署")):
            return "ers_status"

        if self._contains_any(normalized_text, ("赛道状态", "赛道管制", "安全车状态", "安全车", "虚拟安全车", "vsc", "红旗")):
            return "race_control_status"

        if self._contains_any(normalized_text, ("赛道", "前面")) and self._contains_any(
            normalized_text,
            ("怎么了", "什么情况", "出什么事", "出事", "事故", "有管制"),
        ):
            return "race_control_status"

        if self._contains_any(normalized_text, ("进站", "pit", "box", "维修区")):
            if self._contains_any(normalized_text, ("等一圈", "下一圈再", "下一圈")):
                return "pit_one_lap_delay_consequence"
            if self._contains_any(normalized_text, ("不进站", "继续不进站", "如果不进站", "如果继续不进站")):
                return "pit_delay_consequence"
            return "pit_status"

        if self._contains_any(normalized_text, ("服刑", "处理处罚")):
            return "pit_penalty_plan"

        if self._contains_any(normalized_text, ("整体形势", "整体情况", "局势怎么样", "整体局势")):
            return "overall_situation"

        if self._contains_any(normalized_text, ("该攻还是守", "该防还是攻", "现在该攻还是守", "现在该防还是攻")):
            return "attack_or_defend_summary"

        if self._contains_any(normalized_text, ("守和攻哪个代价更低", "攻守哪个代价更低", "现在守和攻哪个代价更低", "现在攻守哪个代价更低")):
            return "attack_defend_tradeoff"

        if self._contains_any(normalized_text, ("主要风险", "还要注意什么", "现在最该注意什么", "还有别的吗")):
            return "main_risk_summary"

        if self._contains_any(normalized_text, ("下一圈", "这几圈", "接下来")) and self._contains_any(
            normalized_text,
            ("注意什么", "该注意什么", "要注意什么", "重点是什么"),
        ):
            return "next_lap_focus"

        if self._contains_any(normalized_text, ("守住", "防住", "防守")) and self._contains_any(
            normalized_text,
            ("会怎样", "会怎么样", "结果会怎样", "结果会怎么样"),
        ):
            return "defend_outcome_projection"

        if self._contains_any(normalized_text, ("进攻", "攻击", "上去", "追上去")) and self._contains_any(
            normalized_text,
            ("会怎样", "会怎么样", "结果会怎样", "结果会怎么样"),
        ):
            return "attack_outcome_projection"

        if self._contains_any(normalized_text, ("保胎",)) and self._contains_any(
            normalized_text,
            ("要不要", "该不该", "现在", "需不需要"),
        ):
            return "tyre_management_advice"

        if self._contains_any(normalized_text, ("省油", "省燃油", "省一点油")) and self._contains_any(
            normalized_text,
            ("要不要", "该不该", "现在", "需不需要"),
        ):
            return "fuel_management_advice"

        if self._contains_any(normalized_text, ("策略", "战术", "现在该", "现在怎么跑")):
            return "current_strategy"

        if (
            self._contains_any(normalized_text, ("刹车点", "刹车提醒", "刹车"))
            or (
                self._contains_any(normalized_text, ("下个长直道", "下一条长直道", "下个大直道", "下一条大直道", "长直道"))
                and self._contains_any(normalized_text, ("帮我", "提醒", "提醒我", "注意", "注意下", "看着", "看一下"))
            )
        ):
            if self._contains_any(normalized_text, ("取消", "关掉", "关闭", "不用了")):
                return "cancel_brake_point_assist"
            if self._contains_any(normalized_text, ("提前一点", "早一点", "再提前一点", "早点报", "报早一点")):
                return "brake_point_assist_earlier"
            if self._contains_any(normalized_text, ("晚一点", "再晚一点", "延后一点", "报晚一点")):
                return "brake_point_assist_later"
            if self._contains_any(normalized_text, ("开了吗", "开着吗", "状态", "有没有开", "还开着吗")):
                return "brake_point_assist_status"
            if (
                self._contains_any(normalized_text, ("下个长直道", "下一条长直道", "下个大直道", "下一条大直道", "长直道"))
                and self._contains_any(normalized_text, ("帮我", "提醒", "提醒我", "注意", "注意下", "看着", "看一下"))
            ):
                return "arm_brake_point_assist"

        if gear_command := corner_gear_command(normalized_text):
            return gear_command
        if self._contains_any(normalized_text, ("档位", "挡位", "几档", "几挡")):
            if self._contains_any(normalized_text, ("关闭", "关掉", "取消", "不用了")):
                return "disable_corner_gear_assist"
            if self._contains_any(normalized_text, ("开了吗", "开着吗", "状态", "有没有开", "还开着吗")):
                return "corner_gear_assist_status"
            if self._contains_any(normalized_text, ("开启", "打开", "帮我报", "提醒我", "建议")) and self._contains_any(
                normalized_text,
                ("每个弯道", "每个弯", "每一弯", "弯道", "入弯", "出弯"),
            ):
                return "enable_corner_gear_assist"

        if self._contains_any(normalized_text, ("进攻模式", "攻击模式")):
            if self._contains_any(normalized_text, ("关闭", "关掉", "取消", "不用了")):
                return "disable_attack_mode"
            if self._contains_any(normalized_text, ("开了吗", "开着吗", "状态", "有没有开", "还开着吗")):
                return "attack_mode_status"
            if self._contains_any(normalized_text, ("开启", "打开", "启动", "进入")):
                return "enable_attack_mode"

        return None

    def _contains_any(self, normalized_text: str, phrases: tuple[str, ...]) -> bool:
        return any(phrase in normalized_text for phrase in phrases)

    def _contains_unhandled_topic(self, normalized_text: str) -> bool:
        return self._contains_any(
            normalized_text,
            (
                "安全车",
                "红旗",
            ),
        )

    def _infer_domain_hint(self, normalized_text: str) -> str:
        if self._contains_any(normalized_text, ("进站", "pit", "box", "维修区")):
            return "pit"
        if self._contains_any(normalized_text, ("天气", "下雨", "雨", "路面", "路况")):
            return "weather"
        if self._contains_any(normalized_text, ("处罚", "罚时", "警告", "stop go", "drive through")):
            return "penalty"
        if self._contains_any(normalized_text, ("车损", "损伤", "损坏", "前翼", "底板", "地板", "发动机", "引擎")):
            return "damage"
        if self._contains_any(normalized_text, ("策略", "战术")):
            return "strategy"
        return "general"
