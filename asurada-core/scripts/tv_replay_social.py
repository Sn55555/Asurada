"""Replay normal driver turns and the scheduled race question through the shared speech queue."""

import os
from contextlib import contextmanager
from dataclasses import replace
from itertools import count
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from personality_acceptance_regression import low_load_state
from phase3_voice_input_regression import _make_turn
from phase3_voice_regression import FakeSpeechBackend, make_strategy_decision
from asurada.models import StrategyDecision
from asurada.output import ConsoleVoiceOutput
from asurada.personality_dialogue import H3_RACE_GOAL_LINES
from asurada.tv_conversation import CHAMPIONSHIP, SOCIAL_SCENES, scene_words
from asurada.voice_input import VoiceInputCoordinator
from asurada.wake_word import WakeWordGate


class RadioFixture:
    def __init__(self):
        self.state = low_load_state(stage=3, kind=None)
        self.output = ConsoleVoiceOutput(backend=FakeSpeechBackend())
        self.mic = VoiceInputCoordinator(wake_word_gate=WakeWordGate(enabled=False), enable_llm_sidecar=False)
        self.turns = count(1)
        self.prompt_job = None
        self.state.raw["lap_distance_m"] = 0

    def finish(self):
        self.output.backend.complete_all()
        self.output.tick()

    def say(self, words):
        before = len(self.output.backend._handles)
        turn = replace(_make_turn(words), turn_id=f"social-{next(self.turns)}")
        self.mic.process_completed_turn(state=self.state, turn=turn, voice_output=self.output, render=False)
        handles = self.output.backend._handles
        return handles[-1]["job"] if len(handles) > before else {}

    def drive(self, kind=None, *, time=100, event="frame"):
        self.state.personality = replace(self.state.personality, clock_s=time, opportunity=kind,
                                         event_id=event, opportunity_age_s=.5 if kind else None)
        return self.output.emit(StrategyDecision([]), state=self.state, render=False)

    def prepare(self, scene):
        if scene.required_prompt:
            if scene.required_prompt == CHAMPIONSHIP:
                self.state.lap_number = 14
                self.state.player.position = 2
                self.drive("overtake", time=100, event="pass")
                self.finish()
                self.drive(time=110)
                job = self.output.backend._handles[-1]["job"]
            else:
                opener = next(s for s in SOCIAL_SCENES if s.line_id == scene.required_prompt and s.opens)
                self.prepare(opener)
                job = self.say(opener.example)
            assert job.get("metadata", {}).get("tv_dialogue_opens_reply"), (scene.line_id, job)
            assert self.output._personality_dialogue.pending_prompt() != scene.required_prompt
            self.prompt_job = job
            self.finish()
            assert self.output._personality_dialogue.pending_prompt() == scene.required_prompt
        if scene.gate == "hold_memory":
            self.say("我该怎么选？")
            self.finish()
            self.say("先保住现在的位置。")
            self.finish()
        if scene.gate == "recent_overtake":
            self.drive("overtake", time=100, event="pass")
            self.finish()
        if scene.gate == "repeated_offtrack":
            self.drive("minor_offtrack", time=70, event="offtrack:1")
            self.finish()
            self.drive("minor_offtrack", time=100, event="offtrack:2")
            self.finish()
        if scene.gate == "green":
            self.state.raw["marshal_zone_flag"] = 1
        if scene.gate == "running":
            self.state.raw.update(engine_blown=False, engine_seized=False, engine_components_damage_pct={"ice": 4})
            self.drive(time=97)
            self.finish()
            self.drive(time=99)
            self.finish()
        if scene.gate == "earlier_braking":
            from driver_experience_regression import extract_reference, pass_frames, frame
            reference = extract_reference()
            from asurada.training_memory import TrainingMemory
            from asurada.driver_experience import RadioExperience
            memory = TrainingMemory(Path(os.environ["ASURADA_CORNER_GEAR_ASSIST_STATE_PATH"]).with_name("racing.sqlite"))
            memory.put_brake_habit(driver="fixture-car", track=reference["track"], corner=reference["corner"], record=reference)
            self.output._radio_experience = RadioExperience(memory, driver="fixture-car")
            for state in pass_frames("brake-demo", 2, 600, 90):
                self.output.emit(StrategyDecision([], record=state.decision_record), state=state, render=False)
            self.state = frame("brake-demo", 2, 260, 602.5)
            self.output.emit(StrategyDecision([], record=self.state.decision_record), state=self.state, render=False)
            self.finish()
        if scene.gate in {"warning", "yellow_warning"}:
            caution = make_strategy_decision(state=self.state, code="LOCAL_YELLOW", priority=90,
                                              title="黄旗", detail="前方黄旗，减速。")
            self.output.emit(caution, state=self.state, render=False)
            self.finish()
        if scene.gate == "report":
            self.say("燃油够跑吗？")
            self.finish()
        if scene.gate == "car_ok":
            self.state.raw.update(tyres_wear_pct=[5]*4, tyres_damage_pct=[0]*4, tyre_blisters_pct=[0]*4,
                brakes_damage_pct=[0]*4, floor_damage_pct=0, diffuser_damage_pct=0, sidepod_damage_pct=0,
                gearbox_damage_pct=0, engine_damage_pct=0, wing_damage_pct=dict(front_left=0, front_right=0, rear=0),
                engine_components_damage_pct=dict(mguh=0, energy_store=0, control_electronics=0, ice=0, mguk=0, turbo_charger=0),
                engine_blown=False, engine_seized=False, drs_fault=False, ers_fault=False)
        if scene.gate == "brake":
            result = self.output._brake_point_assist.arm_next_long_straight(state=self.state)
            assert result.armed, result
        if scene.gate in {"gears", "coaching"}:
            if scene.gate == "coaching":
                self.state.track = "Austria"
            result = self.output._corner_gear_assist.enable(state=self.state)
            assert result.enabled, result
            if scene.gate == "coaching":
                # The held-out Austria T6 approach has enough runway for this 1.34 s recording.
                self.output.backend.clip_duration = lambda text: 1.34 if text == "入弯4档。" else None
                self.state.player.lap_distance_m = 2434.36
                self.state.player.speed_kph = 232.
                self.state.player.pit_status = "NONE"
                self.state.raw.update(lap_distance_m=2434.36, gear=6, throttle=1., brake=0., marshal_zone_flag=0)
                self.drive()
                assert self.output.backend._handles[-1]["job"]["action_code"] == "CORNER_GEAR_T6"
                self.finish()


@contextmanager
def isolated_radio():
    with TemporaryDirectory() as tmp:
        env = {"ASURADA_PERSONALITY_ENABLED":"1", "ASURADA_HUMOR_ENABLED":"1"}
        for name in ("BRAKE_POINT_ASSIST", "CORNER_GEAR_ASSIST", "ATTACK_MODE"):
            env[f"ASURADA_{name}_STATE_PATH"] = str(Path(tmp) / (name + ".json"))
        with patch.dict(os.environ, env):
            yield RadioFixture()


# Each contrast asks about a nearby subject but needs a different answer.
# Run it with the same preceding question, radio assistance and race evidence.
CONTRASTS = {
    "tv01-088712": "刚才为什么又跑出去了？",
    "tv01-099191": "下次能不能早点告诉我？",
    "tv02-061053": "前翼坏了我该怎么办？",
    "tv03-109702": "帮我调一下前翼角度。",
    "tv04-075443": "下次什么时候提醒我？",
    "tv05-024809": "对手的车子是什么状况？",
    "tv05-038845": "照这样跑，我能快多少秒？",
    "tv09-076323": "帮我盯紧后车。",
    "tv09-118145": "是在哪儿开始刹？",
    "tv09-124165": "我现在能加速吗？",
    "tv16-087313": "赛车还能跑几圈？",
    "tv34-105268": "入弯该用几挡？",
    "tv05-037443": "我刚才比平时早刹了多少米？",
    "tv18-060287": "这个弯的档位是多少？",
    "tv21-075686": "我们追得上前车吗？",
    "tv26-047523": "刚才的黄旗是怎么回事？",
    "tv36-130957": "还差多少分能拿冠军？",
    "tv35-109686": "现在还有机会争冠军吗？",
    "tv33-073290": "刚才那辆车是套圈车吗？",
    "tv21-097213": "我现在的位置能保得住吗？",
    "tv24-043616": "我现在是第几名？",
    "tv37-071367": "这套轮胎还能撑多久？",
    "tv37-086253": "这台车的极限速度是多少？",
    "tv33-114915": "后车离我还有多远？",
    "tv36-075473": "还得跑多久才能休息？",
}


def scene_case(scene):
    with isolated_radio() as radio:
        radio.prepare(scene)
        job = radio.say(scene.example)
        meta = job.get("metadata", {})
        wanted, japanese = scene_words(scene)
        if scene.required_prompt == CHAMPIONSHIP:
            if scene.line_id == "tv36-130957":
                wanted, japanese = H3_RACE_GOAL_LINES["wait"]
            elif scene.remember_hold:
                wanted, japanese = H3_RACE_GOAL_LINES["hold"]
        positive = (meta.get("tv_dialogue_id") == scene.line_id and job.get("speak_text") == wanted
                    and meta.get("tv_dialogue_ja") == japanese
                    and (not scene.required_prompt or meta.get("tv_dialogue_prompt_id") == scene.required_prompt))
        radio.finish()
        if scene.opens:
            positive = positive and radio.output._personality_dialogue.pending_prompt() == scene.line_id
        prior = ({"prompt_id": scene.required_prompt, "prompt_spoken": radio.prompt_job["speak_text"],
                  "prompt_japanese": radio.prompt_job["metadata"]["tv_dialogue_ja"], "prompt_completed": True}
                 if radio.prompt_job else {})
    with isolated_radio() as negative_radio:
        if scene.gate == "green":
            negative_radio.state.raw["marshal_zone_flag"] = 3
        if scene.gate == "ahead":
            negative_radio.state.player.position = 1
            negative_radio.state.player.gap_ahead_s = None
        if scene.required_prompt or scene.gate:
            negative_job = negative_radio.say(scene.example)
            reason = "移除前问、遥测依据或已启用的辅助"
        else:
            negative_job = negative_radio.say(scene.example + "还有，前车差多少秒？")
            reason = "同一句追加前车时差问题"
        negative = negative_job.get("metadata", {}).get("tv_dialogue_id") != scene.line_id
    different_question = CONTRASTS[scene.line_id]
    with isolated_radio() as contrast:
        contrast.prepare(scene)
        other = contrast.say(different_question)
        other_id = other.get("metadata", {}).get("tv_dialogue_id")
        negative = negative and other_id != scene.line_id
    reason += f"；在正例相同的前提下另问「{different_question}」，不得拿同一句作答"
    source_replay = {}
    if scene.use_driver_cue or scene.line_id == "tv05-024809":
        from asurada.tv_dialogue import tv_dialogue_line
        line = tv_dialogue_line(scene.line_id)
        cue = next((t for t in reversed(line.turns) if t.end_ms <= line.start_ms and t.speaker != "阿斯拉达"), None)
        if cue:
            with isolated_radio() as original:
                original.prepare(scene)
                response = original.say(cue.chinese)
                verified = response.get("metadata", {}).get("tv_dialogue_id") == scene.line_id
                source_replay = {"source_cue": cue.chinese, "source_cue_pass": verified}
                positive = positive and verified
    return dict(**prior, **source_replay, utterance=scene.example, spoken=job.get("speak_text",""), japanese=meta.get("tv_dialogue_ja",""),
                observed_id=meta.get("tv_dialogue_id"), positive=positive, negative=negative,
                counter_utterance=different_question, counter_observed_id=other_id, counter_spoken=other.get("speak_text",""),
                channel="它问我答" if scene.required_prompt else "我问它答",
                evidence=f"游戏状态夹具；完整话筒转写→语音调度→模拟播放器 start/complete。反例为{reason}。")


def championship_case():
    def run(gain):
        with isolated_radio() as radio:
            radio.state.lap_number = 14
            radio.state.player.position = 2
            radio.drive("overtake" if gain else None, time=100, event="pass")
            radio.finish()
            before = len(radio.output.backend._handles)
            radio.drive(time=110)
            handles = radio.output.backend._handles
            job = handles[-1]["job"] if len(handles) > before else {}
            radio.finish()
            answer = radio.say("当然想，我想拿冠军。")
            radio.finish()
            radio.drive(time=114)
            ids = [h["job"]["metadata"].get("tv_dialogue_id") for h in handles]
            return job, answer, ids.count(CHAMPIONSHIP)
    job, answer, count_questions = run(True)
    wrong, _, _ = run(False)
    meta = job.get("metadata", {})
    return dict(utterance="第14/20圈超到第二，前后车各三秒，十秒后电台空闲",
                spoken=job.get("speak_text", ""), japanese=meta.get("tv_dialogue_ja",""),
                observed_id=meta.get("tv_dialogue_id"), channel="主动播报/它问我答",
                positive=(meta.get("tv_dialogue_id") == CHAMPIONSHIP and count_questions == 1 and
                          answer.get("metadata", {}).get("tv_dialogue_prompt_id") == CHAMPIONSHIP),
                negative=wrong.get("metadata", {}).get("tv_dialogue_id") != CHAMPIONSHIP,
                evidence="正赛状态夹具，经 ConsoleVoiceOutput.emit 调度主动问题，完播后话筒答“当然想，我想拿冠军”；反例取消超车事件。")


def shared_championship_case(interrupt=False, expire_before_start=False):
    """Exercise the authoritative IPC dispatch path, including its second check at playback."""
    import json
    import time
    from dataclasses import asdict
    from uuid import uuid4
    from asurada.assessment import assess_domain
    from asurada.config import AppConfig
    from asurada.speech_clock import speech_time
    from asurada.speech_service import SpeechService
    from asurada.snapshot_contract import snapshot_payload
    from asurada.strategy import StrategyEngine

    with isolated_radio() as radio, TemporaryDirectory() as tmp:
        target = Path(tmp) / "latest.json"
        service = SpeechService(Path(tmp) / "test.sock", session_source=target, output=radio.output)
        engine = StrategyEngine(AppConfig().thresholds)

        def dispatch(method, params):
            return service.dispatch(dict(version="speech-ipc-v1", request_id=uuid4().hex,
                produced_at_monotonic=speech_time(), expires_at=time.time() + 5, method=method, params=params))

        def frame(kind, seconds):
            state = radio.state
            state.lap_number = state.player.lap = 14
            state.player.position = 2
            state.source_timestamp_ms = int(time.time() * 1000)
            state.raw["session_time_s"] = seconds
            hint = state.personality
            assess_domain(state)
            decision = engine.evaluate(state, [])
            state.personality = replace(hint, source_timestamp_ms=state.source_timestamp_ms,
                snapshot_id=state.assessment.snapshot_id, clock_s=seconds, opportunity=kind,
                event_id="confirmed-pass:player" if kind else None, opportunity_age_s=.3 if kind else None)
            return json.loads(json.dumps(snapshot_payload(state, decision))), decision

        def publish(kind, seconds):
            payload, decision = frame(kind, seconds)
            target.write_text(json.dumps(payload))
            params = dict(state=payload, messages=[asdict(m) for m in decision.messages], debug=decision.debug)
            if expire_before_start and kind is None:
                # The caller's snapshot was current on arrival. The publisher then
                # advances the session before the player's final start guard.
                latest, _ = frame(None, 130.)
                read = service.session_probe.read_snapshot
                def advance_publication():
                    row = read()
                    target.write_text(json.dumps(latest))
                    return row
                with patch.object(service.session_probe, "read_snapshot", side_effect=advance_publication):
                    actual = dispatch("emit", params)
                assert actual["lifecycle"]["event"]["metadata"]["error"] == "ValueError: race_goal_question_no_longer_applicable"
            else:
                dispatch("emit", params)
            return payload

        publish("overtake", 100.)
        if interrupt:
            radio.output.reserve_query_turn("interrupt", speech_time() + 10)
            radio.output.reserve_query_turn("interrupt", None)
        radio.finish()
        before = len(radio.output.backend._handles)
        payload = publish(None, 110.)
        fresh = radio.output.backend._handles[before:]
        question_job = fresh[-1]["job"] if fresh else {}
        radio.finish()
        result = dispatch("emit_personality_reply", dict(state=payload, text="当然想，我想拿冠军。", turn_id="driver"))
        return question_job.get("metadata", {}), result.get("output_lifecycle", {}).get("event", {}).get("metadata", {})


def replay_cases():
    rows = {}
    for scene in SOCIAL_SCENES:
        case = scene_case(scene)
        if scene.line_id in rows:
            old = rows[scene.line_id]
            old.setdefault("other_turns", []).append(case)
            old["positive"] = old["positive"] and case["positive"]
            old["negative"] = old["negative"] and case["negative"]
        else:
            rows[scene.line_id] = case
    main = rows[CHAMPIONSHIP] = championship_case()
    question, answer = shared_championship_case()
    cut_question, cut_answer = shared_championship_case(interrupt=True)
    main["positive"] &= question.get("tv_dialogue_id") == CHAMPIONSHIP and answer.get("tv_dialogue_prompt_id") == CHAMPIONSHIP
    main["negative"] &= cut_question.get("tv_dialogue_id") != CHAMPIONSHIP and not cut_answer.get("tv_dialogue_prompt_id")
    late_question, late_answer = shared_championship_case(expire_before_start=True)
    main["negative"] &= late_question.get("tv_dialogue_id") != CHAMPIONSHIP and not late_answer.get("tv_dialogue_prompt_id")
    main["evidence"] += "另经 SpeechService.dispatch 权威快照复验，前序超车播报完播后开问并能回答，中断超车播报或开播前发布态已超过时窗则不开问。"
    from tv_replay_vehicle import replay_temperature_case
    rows["tv35-107110"] = replay_temperature_case()
    return rows


def archive_cases(directory, uid, *, timeline=None):
    """Inject transcripts at real low-load frames without substituting race or relationship facts."""
    from collections import defaultdict, deque
    from copy import deepcopy
    import json
    from asurada.decode import decode_snapshot
    from asurada.personality_runtime import PersonalityRuntime
    from asurada.personality_dialogue import PersonalityDialogue
    from asurada.state import UnifiedStateStore
    from asurada.tv_race_queries import _no_car_damage
    from asurada.tv_driving_cards import _green, _running
    from replay_tv_full_race import race_frames

    # Keep one example per lap/condition. Each file is streamed once.
    rows_by_condition = defaultdict(dict)
    store, personality = UnifiedStateStore(), PersonalityRuntime()
    warning_starts, warning_boundaries = {}, []
    moving = deque(maxlen=40)
    if timeline:
        with Path(timeline).open() as stream:
            parent = json.load(stream)
        if parent["uid"] != uid:
            raise ValueError("wrong timeline session")
        for cue in parent["languages"]["zh"]["starts"]:
            if cue["code"] in {"LOCAL_YELLOW", "DYNAMICS_UNSTABLE", "SAFETY_CAR", "FRONT_WING_DAMAGE", "TYRE_WEAR_ALERT", "ERS_LOW"} and cue["end"] == "complete":
                warning_boundaries.append(cue)
        del parent
    start_refs = {(w["file"], w["line"]) for w in warning_boundaries}
    for filename, number, _, row in race_frames(directory, uid):
        state = decode_snapshot(row)
        if not store.update(state):
            continue
        decision = StrategyDecision(list(state.decision_record.actions), debug=row["debug"], record=state.decision_record)
        if state.personality is None:
            state.personality = personality.observe_snapshot(state, decision, replay=True)
        if (filename, number) in start_refs:
            warning_starts[filename, number] = state, decision
        hint = state.personality
        if not hint or not PersonalityDialogue._observed_moving(state):
            moving.clear()
        else:
            if moving and (moving[-1].session_epoch != state.session_epoch
                           or not 0 <= hint.clock_s - moving[-1].personality.clock_s <= 3):
                moving.clear()
            while moving and hint.clock_s - moving[0].personality.clock_s > 3:
                moving.popleft()
            moving.append(state)
        if not hint or not hint.low_load or hint.concern >= .25 or (decision.messages and decision.messages[0].code != "NONE"):
            continue
        base = dict(file=filename, line=number, lap=state.lap_number, t=round(hint.clock_s, 3), epoch=state.session_epoch)
        def retain(condition, prior=None):
            rows_by_condition[condition].setdefault(state.lap_number, (state, base, prior))
        retain("general")
        if _running(state) and _green(state):
            retain("green")
        if moving and hint.clock_s - moving[0].personality.clock_s >= 1.5:
            retain("running", moving[0])
        if (state.player.position or 0) > 1 and (state.player.gap_ahead_s or 0) > 0:
            retain("ahead")
        if _no_car_damage(state.raw):
            retain("car_ok")
        if hint.opportunity == "overtake":
            retain("recent_overtake")
        for cue in reversed(warning_boundaries):
            end = cue["end_frame"]
            if (end["epoch"] == state.session_epoch and 0 <= hint.clock_s - end["t"] <= 30
                    and (cue["file"], cue["line"]) in warning_starts):
                retain("warning", cue)
                if cue["code"] == "LOCAL_YELLOW":
                    retain("yellow_warning", cue)
    personality.close()
    out = {}
    for index, scene in enumerate(SOCIAL_SCENES):
        if (scene.gate in {"coaching", "repeated_offtrack", "earlier_braking"}
                or scene.required_prompt in {CHAMPIONSHIP, "tv35-109686", "tv33-073290"}):
            continue
        key = scene.gate if scene.gate in {"green", "ahead", "car_ok", "recent_overtake", "yellow_warning", "warning", "running"} else "general"
        frames = rows_by_condition[key]
        target_lap = 1 + index % max(1, state.total_laps)
        for lap in sorted(frames, key=lambda lap: abs(lap - target_lap)):
            current, base, prior = frames[lap]
            with isolated_radio() as radio:
                radio.state = deepcopy(current)
                addon = ""
                if scene.gate in {"brake", "gears"}:
                    command = "开启刹车点辅助" if scene.gate == "brake" else "开启入弯档位提示"
                    control = (radio.output._brake_point_assist.arm_next_long_straight(state=radio.state)
                               if scene.gate == "brake" else radio.output._corner_gear_assist.enable(state=radio.state))
                    if not (getattr(control, "armed", False) or getattr(control, "enabled", False)):
                        continue
                    addon = command + "（注入辅助开关）"
                elif scene.gate == "running":
                    for observed in (prior, current):
                        decision = StrategyDecision(list(observed.decision_record.actions), record=observed.decision_record)
                        radio.output.emit(decision, state=observed, render=False)
                        radio.finish()
                    addon = f"实录发动机及车速从 {prior.personality.clock_s:.3f} 秒持续行驶到本帧"
                elif scene.gate == "recent_overtake":
                    decision = StrategyDecision(list(current.decision_record.actions), record=current.decision_record)
                    radio.output.emit(decision, state=current, render=False)
                    radio.finish()
                    addon = "归档本车超车事件已观察"
                elif scene.gate in {"warning", "yellow_warning"}:
                    earlier, decision = warning_starts[prior["file"], prior["line"]]
                    clock = [prior["t"]]
                    radio.output._personality_dialogue.clock = lambda: clock[0]
                    radio.output.emit(replace(decision, debug=dict(decision.debug)), state=earlier, render=False)
                    jobs = radio.output.backend._handles
                    if not jobs or jobs[-1]["job"]["action_code"] != prior["code"]:
                        continue
                    clock[0] = prior["end_frame"]["t"]
                    radio.finish()
                    clock[0] = current.personality.clock_s
                    addon = f"{prior['code']} 于 {prior['file']} 第{prior['line']}行开播，按整场音轨的完播时刻 {prior['end_frame']['t']} 秒收尾"
                elif scene.gate not in {"green", "car_ok"}:
                    radio.prepare(scene)
                    if scene.required_prompt or scene.gate in {"report", "hold_memory"}:
                        addon = "先注入同场所需对话并完播"
                job = radio.say(scene.example)
                meta = job.get("metadata", {})
                if meta.get("tv_dialogue_id") != scene.line_id or job.get("speak_text") != scene_words(scene)[0]:
                    continue
                evidence = dict(**base, question=scene.example, spoken=job["speak_text"],
                                japanese=meta["tv_dialogue_ja"], stage=current.personality.stage, stage_override=False,
                                channel="它问我答" if scene.required_prompt else "我问它答",
                                evidence="归档帧注入车手转写，模拟播放器；无借用关系阶段" + ("；"+addon if addon else ""))
                if scene.required_prompt:
                    evidence["prompt_id"] = scene.required_prompt
                if scene.line_id in out:
                    out[scene.line_id].setdefault("other_turns", []).append(evidence)
                else:
                    out[scene.line_id] = evidence
                break
    return out


if __name__ == "__main__":
    import argparse
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--logs", type=Path)
    parser.add_argument("--uid")
    parser.add_argument("--timeline", type=Path, help="Whole-race WAV replay JSON for warning completion times")
    parser.add_argument("--archive-output", type=Path)
    args = parser.parse_args()
    if any((args.logs, args.uid, args.archive_output)):
        if not all((args.logs, args.uid, args.archive_output)):
            parser.error("--logs, --uid and --archive-output must be supplied together")
        verified = archive_cases(args.logs, args.uid, timeline=args.timeline)
        args.archive_output.write_text(json.dumps(verified, ensure_ascii=False, indent=2) + "\n")
        print(f"{len(verified)} social cards reached on recorded race states")
    rows = replay_cases()
    failed = {k:v for k,v in rows.items() if not (v["positive"] and v["negative"])}
    print(f"{len(rows)} cards, {len(failed)} failures")
    for k, v in failed.items():
        print(k, v)
    raise SystemExit(bool(failed))
