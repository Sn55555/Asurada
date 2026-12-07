"""Deterministic expression and disposable, context-bound speech opportunities."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import asdict
import os
import time

from .battle_speech import battle_line
from .interaction import SpeechJob
from .output_contracts import CAUTION_SPEECH_CODES, _SpeechEnvelope
from .personality_runtime import POSITIVE_EVENTS, RACE_SESSIONS, personality_enabled
from .personality_setback import SETBACK_LINES
from .personality_pit_advice import PersonalityPitAdvice, TyreObservation, safe_pit_follow_up, tyre_observation
from .persona_registry import get_default_persona
from .tv_conversation import CHAMPIONSHIP, GOAL_SCENE, conversation_scene, scene_metadata, scene_words
from .tv_dialogue import tv_dialogue_line
from .tv_race_radio import in_first_stop_window, race_radio_line

TONE_LINES = {
    "firm": "注意。",
    "concerned": "稳住。",
}
H3_RACE_GOAL_LINES = {
    "choice": ("目前前后都有余量。是继续追领先车，还是守住第二？你决定。",
               "前後に余裕がある。首位を追うか、二位を守るか。君が決めてくれ。"),
    "third": ("目前前后都有余量。是继续往前追，还是守住第三？你决定。",
              "前後に余裕がある。前を追うか、三位を守るか。君が決めてくれ。"),
    "wait": ("明白，你要争冠。前车还远，我建议先追近。是否进攻，你决定。",
             "優勝を狙うんだな。前の車はまだ遠い。まず差を詰めよう。仕掛けるかは君が決めてくれ。"),
    "watch": ("明白，你要争冠。我会盯着前车。什么时候进攻，由你决定。",
              "優勝を狙うんだな。前の車は私が見る。仕掛けるタイミングは君が決めてくれ。"),
    "hold": ("明白，先守住现在的位置。我盯后车。",
             "了解。今の順位を守ろう。後ろの車は私が見る。"),
}
HUMOR_LINES = {
    "banter": ("我是你的搭档。", "一起全力以赴吧。"),
    "memory_overtake": ("还记得我们一起超过那辆车吗？",),
    "memory_fastest_lap": ("我们一起跑出过最快圈。",),
    "timer_joke": ("我是机器。",),
    "calculation_joke": ("我明白你的意思了。",),
}
EVENT_LINES = {
    "overtake": (("超车完成。",), ("超车完成。",), ("隼人，已经超过前车。",), ("隼人，已经超过前车。",)),
    "fastest_lap": (("最快圈已更新。",), ("最快圈已更新。",), ("隼人，刚才那圈是最快圈。",), ("隼人，刚才那圈是最快圈。",)),
    "minor_offtrack": (("刚才跑宽了。注意线路。",), ("刚才跑宽了。注意线路。",), ("隼人，注意赛道边界。",), ("隼人，注意赛道边界。",)),
    "finish": (("比赛结束。",), ("比赛结束。",), ("隼人，我们到终点了。",), ("隼人，我们到终点了。",)),
}
PIT_WINDOW_LINES = (
    "建议评估本圈进站。",
    "本圈可以考虑进站。",
    "建议核对本圈进站条件。",
    "隼人，确认本圈是否适合进站。",
)
PIT_FOLLOW_UP_LINES = {
    "insist": (
        "轮胎磨损偏高。还是建议进站。",
        "这套胎磨损还是高，建议进站。",
        "隼人，这套胎磨损还高。找机会进站。",
        "隼人，这套胎别再撑了。建议进站。",
    ),
    "revise": (
        "新胎磨损正常。进站提醒取消。",
        "换胎确认。新胎磨损正常，取消进站提醒。",
        "隼人，新胎磨损正常。刚才的进站提醒取消。",
        "隼人，新胎状态正常。取消进站提醒。",
    ),
    "admit": (
        "刚才判错了。磨损正常，先不进站。",
        "刚才是我看错了。这套胎还能跑，先不进站。",
        "隼人，刚才我判错了。磨损正常，留在赛道上。",
        "隼人，我刚才的判断有误。磨损正常，先不进站。",
    ),
}
PIT_FOLLOW_UP_CODES = {
    "insist": "PERSONALITY_PIT_INSIST",
    "revise": "PERSONALITY_PIT_REVISE",
    "admit": "PERSONALITY_PIT_ADMIT",
}

BANTER_PROMPTS = {"开个玩笑", "讲个笑话", "吐槽一下", "我们配合怎么样"}
JOKE_OPT_OUT = {"这个别再提", "这个梗别再提", "这个玩笑别再提"}
DRIVER_JOKES = {"计时器累了": "timer_joke", "你算慢了": "calculation_joke"}


def _banter_text(text: str | None) -> str:
    spoken = (text or "").strip().strip("，。！？,.!?").strip()
    return spoken.removeprefix("阿斯拉达").lstrip("，, ")


def tv_reply_id(text: str | None) -> str | None:
    scene = conversation_scene(text)
    return scene.line_id if scene else None


def banter_requested(text: str | None) -> bool:
    spoken = _banter_text(text)
    return (tv_reply_id(text) is not None or spoken in BANTER_PROMPTS
            or spoken in DRIVER_JOKES or spoken in JOKE_OPT_OUT)


def joke_opt_out_requested(text: str | None) -> bool:
    return _banter_text(text) in JOKE_OPT_OUT


class PersonalityDialogue:
    def __init__(self, clock=time.monotonic, wall_clock=time.time) -> None:
        self.enabled = personality_enabled()
        self.profile = get_default_persona()
        self.humor_allowed = (self.enabled and self.profile.humor_affinity > 0
                              and os.getenv("ASURADA_HUMOR_ENABLED", "1") != "0")
        self.quiet = False
        self.humor_level = "normal"
        self.clock = clock
        self.wall_clock = wall_clock
        self.battle_history = {}
        self.last_humor = None
        self.last_optional = None
        self.last_by_kind: dict[str, float] = {}
        self.next_line: dict[str, int] = {}
        self.seen: OrderedDict[str, None] = OrderedDict()
        self.pit_advice = PersonalityPitAdvice()
        self.last_joke: str | None = None
        self.muted_jokes: set[str] = set()
        self.answer_deadline = 0.0
        self.prompt_id = None

        self.recent_spoken = {}
        self.hold_position_requested = False
        self.offtracks = OrderedDict()
        self.running_window = None
        self.earlier_reference = None
        self.last_gain = None
        self.completed_gain_id = None
        self.asked_championship = False

    def pending_prompt(self):
        return self.prompt_id if self.clock() < self.answer_deadline else None

    def gate_open(self, scene, state, event):
        gate = scene.gate
        if gate == "car_ok":
            from .tv_race_queries import _no_car_damage
            return _no_car_damage(state.raw)
        if gate in {"brake", "gears"}:
            return event.get("assist_active") is True
        if gate == "green":
            from .tv_driving_cards import _green, _running
            return _running(state) and _green(state)
        if gate == "running":
            window = self.running_window
            return bool(window and state.personality and self._observed_moving(state)
                        and 0 <= state.personality.clock_s - window[1] <= 1
                        and state.personality.clock_s - window[0] >= 1.5)
        if gate == "hold_memory":
            return self.hold_position_requested
        if gate == "recent_overtake":
            hint = state.personality
            return bool(hint and self.last_gain and 0 <= hint.clock_s - self.last_gain[1] <= 30)
        if gate == "ahead":
            return (state.player.position or 0) > 1 and (state.player.gap_ahead_s or 0) > 0
        if gate == "repeated_offtrack":
            return bool(state.personality and sum(0 <= state.personality.clock_s - t <= 90 for t in self.offtracks.values()) >= 2)
        if gate == "earlier_braking":
            ref = self.earlier_reference
            return bool(ref and ref[:2] == (state.track, state.lap_number) and self.clock() - ref[2] <= 12)
        if gate in {"warning", "yellow_warning", "coaching", "report"}:
            return self.clock() - self.recent_spoken.get(gate, float("-inf")) <= 30
        return not gate

    @staticmethod
    def _observed_moving(state):
        raw = state.raw
        damage = raw.get("engine_components_damage_pct")
        return (raw.get("session_type") in RACE_SESSIONS and raw.get("result_status") == 2
                and raw.get("pit_status_code") == 0 and not raw.get("session_paused")
                and isinstance(damage, dict) and type(damage.get("ice")) in (int, float) and 0 <= damage["ice"] < 100
                and raw.get("engine_blown") is False and raw.get("engine_seized") is False
                and type(state.player.speed_kph) in (int, float) and 30 <= state.player.speed_kph < 450)

    def race_goal_due(self, state):
        hint = state.personality
        return (self.last_gain is not None and self.completed_gain_id == self.last_gain[0]
                and not self.asked_championship and not self.hold_position_requested
                and 8 <= hint.clock_s - self.last_gain[1] <= 25 and hint.stage >= 2
                and not hint.opportunity and not self.pending_prompt()
                and hint.tone in {"calm", "excited"} and hint.concern * self.profile.empathy < .25
                and state.raw.get("session_type") in RACE_SESSIONS and state.raw.get("result_status") == 2
                and state.total_laps > 0 and state.total_laps / 2 <= state.lap_number < state.total_laps - 1
                and state.player.position in (2, 3) and self.last_gain[2] == state.player.position
                and (state.player.gap_ahead_s or 0) >= 2.5
                and (state.player.gap_behind_s or 0) >= 2.5)

    @property
    def humor_enabled(self) -> bool:
        return self.humor_allowed and not self.quiet and self.humor_level != "off"

    def configure(self, params: dict) -> dict:
        if not isinstance(params, dict) or set(params) - {"quiet", "humor"}:
            raise ValueError("invalid_personality_preferences")
        quiet = params.get("quiet", self.quiet)
        humor = params.get("humor", self.humor_level)
        if type(quiet) is not bool or humor not in ("off", "low", "normal"):
            raise ValueError("invalid_personality_preferences")
        self.quiet, self.humor_level = quiet, humor
        if quiet:
            self.answer_deadline = 0.0
        return {"quiet": self.quiet, "humor": self.humor_level, "humor_enabled": self.humor_enabled}

    def suppresses_job(self, job: SpeechJob) -> bool:
        metadata = job.metadata
        if self.quiet:
            return bool(metadata.get("optional_personality") or metadata.get("pit_follow_up") == "insist")
        return not self.humor_enabled and bool(metadata.get("humor"))

    def battle(self, state, direction, meta, fallback):
        if not self.enabled or self.quiet:
            return fallback, {}
        hint = state.personality
        return battle_line(state, direction, meta, fallback, self.battle_history.get(direction),
                           hint if hint and hint.matches(state) else None)

    def personalize(self, state, text: str, *, protected: bool = False, strategy_code: str | None = None) -> tuple[str, dict]:
        hint = state.personality if state is not None else None
        if not self.enabled:
            return text, {}
        if self.quiet:
            return text, {"tone": "calm", "reason": "personality_quiet"}
        if hint is None or not hint.matches(state):
            return text, {"reason": "personality_snapshot_unavailable"}
        separator = " " if text.endswith(("。", "！", "？", ".", "!", "?")) else "。 "
        if strategy_code == "BOX_WINDOW":
            return f"{text}{separator}{PIT_WINDOW_LINES[hint.stage]}", {"tone": "firm", "stage": hint.stage}
        if strategy_code in {"PIT_NOW", "BOX_NOW"}:
            return f"{text}{separator}当前是推荐进站窗口，建议本圈进站。", {"tone": "firm", "stage": hint.stage}
        tone = hint.tone
        if tone == "excited":
            # Residual emotion from a lap or pass should not congratulate an unrelated query.
            tone = "firm" if protected or strategy_code in CAUTION_SPEECH_CODES else "calm"
        personality = {"tone": tone, "stage": hint.stage, "event_id": hint.event_id, "trigger": hint.trigger}
        if protected:
            return text, {**personality, "reason": "protected_speech"}
        line = TONE_LINES.get(tone)
        return (f"{line} {text}" if line is not None else text), personality

    def context_current(self, state, *, live: bool) -> bool:
        hint = state.personality if state is not None else None
        if hint is None or not hint.matches(state) or not hint.low_load:
            return False
        return not live or 0 <= self.wall_clock() * 1000 - state.source_timestamp_ms <= 1000

    def opportunity(self, state, *, live: bool, event: dict, task: dict, output_id,
                    persona, direct: bool = False) -> _SpeechEnvelope | None:
        if not self.enabled or self.quiet or not self.context_current(state, live=live):
            return None
        hint = state.personality
        line_id = None
        scene = None
        if direct:
            spoken = _banter_text(event.get("query_text"))
            scene = conversation_scene(event.get("query_text"), self.pending_prompt())
            line_id = scene.line_id if scene else None
            if hint.opportunity in SETBACK_LINES or hint.concern * self.profile.empathy >= .25:
                return None
            if scene and (hint.stage < scene.stage or scene.playful and not self.humor_enabled):
                return None
            if scene and (not self.gate_open(scene, state, event)
                          or scene.required_prompt and scene.required_prompt != self.pending_prompt()):
                return None
            if scene and scene.finish and (state.raw.get("session_type") not in RACE_SESSIONS
                    or state.raw.get("result_status") != 3 or scene.finish == "won" and state.player.position != 1):
                return None
            if line_id is None and (not self.humor_enabled or hint.stage < 2):
                return None
            kind = line_id or DRIVER_JOKES.get(spoken, "banter")
            action_code = "QUERY_TV_DIALOGUE" if line_id else "PERSONALITY_BANTER"
            identity = str(event["request_id"])
            if (kind == "banter" and self.humor_level == "normal"
                    and hint.stage >= 3 and hint.memory_kind in {"overtake", "fastest_lap"}):
                kind = "memory_" + hint.memory_kind
        elif self.race_goal_due(state):
            scene = GOAL_SCENE
            line_id = kind = CHAMPIONSHIP
            identity = f"{hint.session_uid}:{hint.session_epoch}:championship-question"
            action_code = "PERSONALITY_RACE_GOAL"
        else:
            kind = hint.opportunity
            identity = hint.event_id
            if (kind not in EVENT_LINES and kind not in SETBACK_LINES or not identity or hint.opportunity_age_s is None
                    or not 0 <= hint.opportunity_age_s <= 2):
                return None
            if kind == "finish" and not self.humor_enabled:
                return None
            action_code = "PERSONALITY_" + kind.upper()
        if identity in self.seen:
            return None
        if len(self.seen) >= 512:
            self.seen.popitem(last=False)
        self.seen[identity] = None
        now = self.clock() if live else hint.clock_s
        event_stage = hint.stage if self.humor_enabled else 0
        humor_interval, repeat_interval = 45, 120
        if self.humor_level == "low":
            event_stage = min(event_stage, 1)
            humor_interval, repeat_interval = 90, 240
        setback = kind in SETBACK_LINES
        humorous = scene.playful if scene else (
            not setback and (kind not in EVENT_LINES or event_stage >= (2 if kind == "finish" else 1)))
        if line_id is None and self.last_optional is not None and now - self.last_optional < 8:
            return None
        if humorous and (self.last_humor is not None and now - self.last_humor < humor_interval
                or kind in self.last_by_kind and now - self.last_by_kind[kind] < repeat_interval):
            return None
        if line_id:
            original = tv_dialogue_line(line_id)
            if original.needs_review:
                return None
            lines = (scene_words(scene)[0],)
        elif setback:
            lines = (SETBACK_LINES[kind],)
        elif kind in EVENT_LINES:
            lines = EVENT_LINES[kind][event_stage]
        else:
            lines = HUMOR_LINES[kind]
        if kind == "finish" and self.profile.pride < .5:
            lines = ("完赛了，做得好。",)
        if humorous:
            lines = tuple(line for line in lines if line not in self.muted_jokes)
            if not lines:
                return None
        tone = "concerned" if setback else "excited" if kind in POSITIVE_EVENTS else "calm"
        variant_key = f"{kind}:H{event_stage}"
        line_index = self.next_line.get(variant_key, 0)
        line = lines[line_index % len(lines)]
        tv_metadata = scene_metadata(scene) if scene else {}
        h3_goal = None
        if hint.stage >= 3 and line_id == CHAMPIONSHIP and not direct:
            h3_goal = "choice" if state.player.position == 2 else "third"
        elif hint.stage >= 3 and direct and line_id == "tv36-130957" and scene.required_prompt == CHAMPIONSHIP:
            gap = state.player.gap_ahead_s
            h3_goal = "wait" if gap is not None and gap >= 2.5 else "watch"
        elif hint.stage >= 3 and direct and scene and scene.remember_hold and scene.required_prompt == CHAMPIONSHIP:
            h3_goal = "hold"
        if h3_goal:
            line, japanese = H3_RACE_GOAL_LINES[h3_goal]
            tv_metadata.update(tv_dialogue_use="adapted", tv_dialogue_zh=line, tv_dialogue_ja=japanese)
        if not direct and line_id == CHAMPIONSHIP:
            tv_metadata["tv_goal_gain_id"] = self.last_gain[0]
        if not direct and not scene:
            line, tv_metadata = race_radio_line(kind, line)
            if humorous and line in self.muted_jokes:
                return None
        return _SpeechEnvelope(
            job=SpeechJob(
                output_event_id=output_id(),
                interaction_session_id=str(event.get("interaction_session_id") or f"runtime:{state.session_uid}"),
                turn_id=str(event.get("turn_id") or identity),
                request_id=identity,
                snapshot_binding_id=str(event.get("snapshot_binding_id") or hint.snapshot_id),
                source_kind="query_response" if direct else "personality_optional",
                action_code=action_code,
                priority=0,
                speak_text=line,
                cancelable=True,
                persona_id=persona.persona_id,
                voice_profile_id=persona.voice_profile_id,
                metadata={**tv_metadata,
                          **({"tv_dialogue_opens_reply": True} if scene and scene.opens else {}),
                          **({"tv_dialogue_prompt_id": scene.required_prompt} if scene and scene.required_prompt else {}),
                          **({"driver_chose_hold": True} if scene and scene.remember_hold else {}),
                          "personality": {"opportunity": kind, "humorous": humorous, "stage": hint.stage,
                                          "event_id": identity, "tone": tone},
                          "optional_personality": True, "personality_clock": now,
                          "personality_variant_key": variant_key,
                          "joke_line": line if humorous else None,
                          "humor": (kind, now) if humorous else None, "repeatable": False},
            ),
            interaction_input_event=event,
            task_handle=task,
        )

    def mute_last_joke(self) -> str | None:
        line = self.last_joke
        if line is not None:
            self.muted_jokes.add(line)
            self.last_joke = None
        return line

    def observe_pit_advice(self, state, *, live: bool) -> None:
        if not self.enabled:
            return
        hint = state.personality
        fresh = not live or 0 <= self.wall_clock() * 1000 - state.source_timestamp_ms <= 1000
        if fresh and hint and hint.matches(state) and self._observed_moving(state):
            then = self.running_window
            begin = then[0] if then and 0 <= hint.clock_s - then[1] <= 3 else hint.clock_s
            self.running_window = (begin, hint.clock_s)
        else:
            self.running_window = None
        if fresh and hint and hint.matches(state) and hint.event_id:
            if hint.opportunity == "minor_offtrack" and hint.event_id not in self.offtracks:
                self.offtracks[hint.event_id] = hint.clock_s
                if len(self.offtracks) > 4:
                    self.offtracks.popitem(last=False)
            if hint.opportunity == "overtake" and (not self.last_gain or self.last_gain[0] != hint.event_id):
                self.last_gain = (hint.event_id, hint.clock_s, state.player.position)
        self.pit_advice.observe(tyre_observation(state) if hint is not None and hint.matches(state) and fresh else None)

    def pit_original_metadata(self) -> dict:
        observation = self.pit_advice.current
        if observation is None or observation.verdict != "box_now":
            return {}
        return {"tyre_pit_original": asdict(observation)}

    def record_pit_response(self, output_event_id: str) -> bool:
        return self.pit_advice.acknowledge(output_event_id)

    def pit_follow_up(self, state, *, event: dict, task: dict, output_id, persona) -> _SpeechEnvelope | None:
        kind = self.pit_advice.due()
        if kind is None or (self.quiet and kind == "insist") or not safe_pit_follow_up(state):
            return None
        hint = state.personality
        stage = 0 if self.quiet else hint.stage
        code = PIT_FOLLOW_UP_CODES[kind]
        line = PIT_FOLLOW_UP_LINES[kind][stage]
        tv_metadata = {}
        if kind == "insist" and in_first_stop_window(state):
            line, tv_metadata = race_radio_line("pit_insist", line)
        return _SpeechEnvelope(
            job=SpeechJob(
                output_event_id=output_id(),
                interaction_session_id=str(event.get("interaction_session_id") or f"runtime:{state.session_uid}"),
                turn_id=str(event.get("turn_id") or "pit-follow-up"),
                request_id=f"{code}:{hint.snapshot_id}",
                snapshot_binding_id=hint.snapshot_id,
                source_kind="strategy_broadcast",
                action_code=code,
                priority=50,
                speak_text=line,
                cancelable=True,
                persona_id=persona.persona_id,
                voice_profile_id=persona.voice_profile_id,
                metadata={**tv_metadata, "pit_follow_up": kind, "repeatable": False,
                          "personality": {"tone": "firm", "stage": stage}},
            ),
            interaction_input_event=event,
            task_handle=task,
        )

    def completed(self, job: SpeechJob) -> None:
        if job.metadata.get("tv_dialogue_opens_reply"):
            self.prompt_id = job.metadata["tv_dialogue_id"]
            self.answer_deadline = self.clock() + 30
        if job.metadata.get("driver_chose_hold"):
            self.hold_position_requested = True
        if job.metadata.get("experience_kind") == "brake_habit":
            comparison = job.metadata.get("experience_context") or {}
            self.earlier_reference = ((comparison.get("track"), comparison.get("lap"), self.clock())
                                      if comparison.get("direction") == "更早" else None)
        if job.action_code in CAUTION_SPEECH_CODES or job.action_code in {"LOCAL_YELLOW", "SAFETY_CAR", "DYNAMICS_UNSTABLE"}:
            self.recent_spoken["warning"] = self.clock()
        if job.action_code == "LOCAL_YELLOW":
            self.recent_spoken["yellow_warning"] = self.clock()
        if job.source_kind in {"brake_point_assist", "corner_gear_assist"} or job.action_code.startswith("ATTACK_MODE_"):
            self.recent_spoken["coaching"] = self.clock()
        if job.source_kind == "query_response" and job.metadata.get("query_kind") in {
                "tyre_status", "fuel_status", "front_gap", "rear_gap", "ers_status", "race_position", "damage_status"}:
            self.recent_spoken["report"] = self.clock()
        spoken = job.metadata.get("personality") or {}
        if spoken.get("opportunity") == "overtake" and self.last_gain and self.last_gain[0] == spoken.get("event_id"):
            self.completed_gain_id = spoken["event_id"]
        if spoken.get("battle"):
            self.battle_history[spoken["battle"]] = spoken
        if job.metadata.get("joke_line") and job.metadata["joke_line"] not in self.muted_jokes:
            self.last_joke = job.metadata["joke_line"]
        evidence = job.metadata.get("tyre_pit_original")
        if evidence:
            self.pit_advice.original_completed(TyreObservation(**evidence), job.output_event_id)
        kind = job.metadata.get("pit_follow_up")
        if kind in {"revise", "admit"}:
            self.pit_advice.retire()

    def started(self, job: SpeechJob) -> None:
        self.answer_deadline = 0.0
        if job.metadata.get("tv_dialogue_id") == CHAMPIONSHIP:
            self.asked_championship = True
        if job.metadata.get("pit_follow_up") == "insist":
            self.pit_advice.insisted = True
        if job.metadata.get("optional_personality"):
            self.last_optional = job.metadata["personality_clock"]
            variant_key = job.metadata["personality_variant_key"]
            self.next_line[variant_key] = self.next_line.get(variant_key, 0) + 1
        humor = job.metadata.get("humor")
        if humor is not None:
            kind, now = humor
            # A newer, still-playing joke makes a previous clip an ambiguous referent.
            self.last_joke = None
            self.last_humor = now
            self.last_by_kind[kind] = now

    def bind(self, *, replay: bool) -> None:
        self.answer_deadline = 0.0
        self.recent_spoken.clear()
        self.hold_position_requested = False
        self.offtracks.clear()
        self.running_window = None
        self.earlier_reference = None
        self.last_gain = None
        self.completed_gain_id = None
        self.asked_championship = False
        self.battle_history.clear()
        self.pit_advice = PersonalityPitAdvice()
        self.last_joke = None
        # Live cooldown spans races. Capture time restarts at a scope boundary.
        if replay:
            self.last_optional = None
            self.last_humor = None
            self.last_by_kind.clear()
            self.next_line.clear()
            self.seen.clear()
