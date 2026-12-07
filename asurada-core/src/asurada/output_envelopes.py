"""Construct immutable submission envelopes; never own playback."""
from __future__ import annotations
from dataclasses import asdict, replace
from .fuel_feedback import fuel_observation
from .capability_definitions import capability_speech_priority
from .defence_radio import applicable as defence_applicable
from .defence_field import rear_gap_view
from .battle_speech import defence_line
from .attack_outcome import relative_position
from .attack_mode import AttackModeReminder
from .attack_opportunity import PlayingForecast, front_target, validate_attack_cue
from typing import Any
from .interaction import SpeechJob
from .models import SessionState, StrategyDecision, StrategyMessage
from .race_control import SC_LEAVING, SC_RETURNED, SC_RETURNING
from .output_contracts import _SpeechEnvelope, strategy_speech_band
from .tv_race_radio import GRID_START_CONTACT, grid_lights_current, race_radio_line
from .wheel_telemetry import TYRE_DAMAGE, TYRE_WEAR_ALERT, tyre_alert
from .vehicle_contact import CONTACT_LINES
from .wing_damage import FRONT_WING_DAMAGE, SIDES, wing_values


class OutputEnvelopeBuilder:
    """Construct immutable submission envelopes; never own playback. Shared state lives on ConsoleVoiceOutput."""

    def _build_strategy_envelope(
        self,
        *,
        decision: StrategyDecision,
        interaction_input_event: dict[str, Any],
        task_handle: dict[str, Any],
        final_voice_action: dict[str, Any],
        state: SessionState | None = None,
    ) -> _SpeechEnvelope | None:
        top = decision.messages[0] if decision.messages else None
        sc_text = self._safety_car_radio.current(state)
        if sc_text in (SC_RETURNING, SC_RETURNED) and (
                top is None or top.code == "SAFETY_CAR" or strategy_speech_band(top.code) < 4):
            top = StrategyMessage(SC_LEAVING, 90, sc_text, "")
            final_voice_action = {"code": SC_LEAVING, "speak_text": sc_text, "priority": top.priority}
        elif top is None or not final_voice_action:
            return None
        elif top.code == "SAFETY_CAR" and state is not None and sc_text is None:
            return None
        if (state is not None and top.code == "LOW_FUEL" and final_voice_action.get("code", top.code) == top.code
                and self._fuel_radio_covered()):
            # The HUD still owns the primary alert. Offer only the arbiter's
            # other admitted actions, with their own wording and delivery guards.
            for idx, candidate in enumerate(decision.messages[1:], 1):
                if candidate.code in {"LOW_FUEL", "NONE"}:
                    continue
                alternate = self._build_strategy_envelope(
                    decision=replace(decision, messages=decision.messages[idx:]),
                    interaction_input_event=interaction_input_event, task_handle=task_handle,
                    final_voice_action={"code": candidate.code, "speak_text": candidate.title,
                                        "priority": candidate.priority}, state=state,
                )
                if alternate is not None:
                    # The builder can prefer a current wing or safety-car alert.
                    chosen = next((m for m in decision.messages[idx:] if m.code == alternate.job.action_code), None)
                    if chosen is not None:
                        alternate.job.metadata["fuel_secondary"] = {"code": chosen.code, "title": chosen.title}
                    return alternate
            return None
        grid_metadata = {}
        if (top.code == "NONE" and final_voice_action.get("code") == "NONE"
                and state is not None and not self._grid_start_offered
                and self._personality_dialogue.enabled and not self._personality_dialogue.quiet
                and grid_lights_current(state, first_only=True)):
            self._grid_start_offered = True
            if self._active_envelope is not None or self._pending_envelope is not None or self.query_busy():
                return None
            text, grid_metadata = race_radio_line("grid_start", None)
            duration = getattr(self.backend, "clip_duration", None)
            if duration is not None and duration(text) is None:
                return None
            top = StrategyMessage(GRID_START_CONTACT, 30, text, "")
            final_voice_action = {"code": top.code, "speak_text": text, "priority": top.priority}
        # The HUD can keep showing persistent tyre wear. Use its radio slot for
        # an admitted wing warning until the driver has heard the new damage.
        if (state is not None and (top.code == TYRE_WEAR_ALERT or top.code in CONTACT_LINES)
                and final_voice_action.get("code") == top.code):
            wing = next((item for item in decision.messages[1:] if item.code == FRONT_WING_DAMAGE), None)
            if wing is not None:
                levels = wing_values(state)
                sides = [side for side, label in SIDES.items() if label in wing.title]
                if sides and all(levels.get(side) is not None for side in sides) and (
                    top.code in self._announced_episodes
                    or any(levels[side] > self._wing_completed.get(side, -1) for side in sides)
                ):
                    top = wing
                    final_voice_action = {"speak_text": wing.title, "priority": wing.priority}
        if decision.debug.get("pit_broadcast_muted") and top.code in {"BOX_WINDOW", "BOX_NOW", "PIT_NOW"}:
            return None
        if state is not None and top.code == "DEFEND_WINDOW" and "defence_forecast" in decision.debug:
            return None  # The target-bound radio path owns this action.
        if top.code == "ATTACK_WINDOW" and state is not None and self.attack_deferred(state):
            return None
        if top.code == "ATTACK_WINDOW" and ("attack_selection" in decision.debug or
                state is not None and self._attack_mode.manages_opportunities(state, decision)):
            return None
        if top.code in {"NONE", "FRONT_LOAD"} or top.code in self._announced_episodes:
            return None
        pit_metadata = self._personality_dialogue.pit_original_metadata() if state is not None and top.code == "BOX_WINDOW" else {}
        active = self._active_envelope
        if state is not None and top.code == "BOX_WINDOW" and (
                pit_metadata.get("tyre_pit_original", {}).get("pit")
                or self._personality_dialogue.pit_advice.original is not None
                or (active is not None and active.job.metadata.get("tyre_pit_original"))):
            return None
        interrupt = bool(final_voice_action.get("interrupt", False))
        protected = strategy_speech_band(top.code, interrupt) >= 3
        speak_text, personality = self._personality_dialogue.personalize(
            state, str(final_voice_action.get("speak_text") or top.title), protected=protected, strategy_code=top.code)
        paired_tyre_alert = state is not None and top.code in {TYRE_DAMAGE, TYRE_WEAR_ALERT} and (
            top.code, top.title) == tyre_alert(state.raw.get("tyres_damage_pct"), state.raw.get("tyres_wear_pct"))
        if paired_tyre_alert:
            speak_text = top.title
        if grid_metadata:
            speak_text = top.title
        fuel = fuel_observation(state) if (
            state is not None and top.code == "LOW_FUEL"
            and self._personality_dialogue.enabled and not protected
        ) else None
        if fuel is not None:
            speak_text = f'{speak_text.rstrip("。")}。安全时可提前收油。'
        subject_metadata = {}
        if state is not None and top.code in ("SAFETY_CAR", SC_LEAVING):
            speak_text = sc_text
            subject_metadata.update(safety_car_revision=self._safety_car_radio.revision,
                                    safety_car_mode=state.safety_car,
                                    semantic_subject=sc_text, repeatable=False)
        if top.code in CONTACT_LINES:
            contact = decision.record.arbitration.get("vehicle_contact") if decision.record else None
            if not contact or contact["id"] == self._announced_contact or contact["code"] != top.code:
                return None
            interrupt = False
            speak_text = CONTACT_LINES[top.code]
            subject_metadata.update(contact_id=contact["id"], semantic_subject=contact["id"], repeatable=False)
        if top.code == FRONT_WING_DAMAGE:
            subject_metadata["wing_sides"] = tuple(side for side, label in SIDES.items() if label in top.title)
        elif top.code == "ATTACK_WINDOW" and state is not None:
            rival = front_target(state)
            if rival is not None:
                subject_metadata.update(front_car_index=rival.car_index, semantic_subject=("attack", rival.car_index))
        output_event_id = self._next_output_event_id()
        return _SpeechEnvelope(
            job=SpeechJob(
                output_event_id=output_event_id,
                interaction_session_id=str(interaction_input_event.get("interaction_session_id") or "runtime:unknown"),
                turn_id=str(interaction_input_event.get("turn_id") or "turn:unknown"),
                request_id=str(interaction_input_event.get("request_id") or "req:unknown"),
                snapshot_binding_id=str(interaction_input_event.get("snapshot_binding_id") or "snap:unknown"),
                source_kind="strategy_broadcast",
                action_code=top.code,
                priority=int(final_voice_action.get("priority") or top.priority or 0),
                speak_text=speak_text,
                cancelable=strategy_speech_band(top.code) != 4,
                persona_id=self.persona.persona_id,
                voice_profile_id=self.persona.voice_profile_id,
                metadata={
                    "source": "strategy_broadcast",
                    **grid_metadata,
                    **({"repeatable": False} if grid_metadata else {}),
                    **({"paired_tyre_alert": True} if paired_tyre_alert else {}),
                    **pit_metadata,
                    **({"fuel_original": asdict(fuel)} if fuel is not None else {}),
                    **({"pit_decision_id": decision.record.decision_id if decision.record else None,
                        "pit_source_timestamp_ms": state.source_timestamp_ms} if pit_metadata else {}),
                    "interrupt": interrupt,
                    "semantic_subject": final_voice_action.get("semantic_subject") or top.title,
                    **subject_metadata,
                    **({"personality": personality} if personality else {}),
                    "persona_id": self.persona.persona_id,
                    "voice_profile_id": self.persona.voice_profile_id,
                },
            ),
            interaction_input_event=interaction_input_event,
            task_handle=task_handle,
        )


    def _apply_tv_race_report(self, state, envelope, trigger):
        from .tv_race_integration import reviewed_alerts
        job = envelope.job
        if job.metadata.get("tv_dialogue_id"):
            return
        fallback = job.speak_text
        for words in reviewed_alerts(state, trigger, fallback):
            if self._tv_clip_fits(words):
                job.metadata.update(words)
                job.metadata.update(tv_race_trigger=trigger, tv_fallback_text=fallback)
                job.speak_text = words["tv_dialogue_zh"]
                break

    def _tv_clip_fits(self, words):
        measure = getattr(self.backend, "tv_clip_duration", None)
        if measure is None:
            measure = getattr(self.backend, "clip_duration", None)
            seconds = measure(words["tv_dialogue_zh"]) if measure else None
        else:
            seconds = measure(words)
        if measure is None:
            return True
        if seconds is None or seconds > words.get("tv_max_seconds", float("inf")):
            return False
        words["tv_clip_seconds"] = seconds
        return True

    def _idle_tv_report(self, state, event, task):
        from .tv_race_integration import reviewed_alerts
        if self._tv_last_report_ms is not None and state.source_timestamp_ms - self._tv_last_report_ms < 15000:
            return None
        for words in reviewed_alerts(state, "NONE", ""):
            subject = (words["tv_dialogue_id"], str(words.get("tv_alert_key", "")))
            already_heard = (subject in self._tv_report_heard if words.get("tv_once_per_session")
                             else self._tv_report_heard.get(subject) == state.lap_number)
            if not already_heard and self._tv_clip_fits(words):
                break
        else:
            return None
        return _SpeechEnvelope(
            job=SpeechJob(output_event_id=self._next_output_event_id(),
                          interaction_session_id=event.get("interaction_session_id", "runtime:unknown"),
                          turn_id=event.get("turn_id", "turn:unknown"), request_id=event.get("request_id", "req:unknown"),
                          snapshot_binding_id=event.get("snapshot_binding_id", "snap:unknown"),
                          source_kind="strategy_broadcast", action_code="TV_RACE_REPORT", priority=20,
                          speak_text=words["tv_dialogue_zh"], cancelable=True,
                          persona_id=self.persona.persona_id, voice_profile_id=self.persona.voice_profile_id,
                          metadata={**words, "tv_race_trigger": "NONE", "semantic_subject": subject,
                                    "repeatable": False}),
            interaction_input_event=event, task_handle=task)

    def _build_query_envelope(
        self,
        *,
        input_event: dict[str, Any],
        task_handle: dict[str, Any],
        schema: dict[str, Any],
        speak_text: str,
        action_code: str,
        personality: dict[str, Any] | None = None,
    ) -> _SpeechEnvelope:
        return _SpeechEnvelope(
            job=SpeechJob(
                output_event_id=self._next_output_event_id(),
                interaction_session_id=str(input_event.get("interaction_session_id") or "runtime:unknown"),
                turn_id=str(input_event.get("turn_id") or "turn:unknown"),
                request_id=str(input_event.get("request_id") or "req:unknown"),
                snapshot_binding_id=str(input_event.get("snapshot_binding_id") or "snap:unknown"),
                source_kind="query_response",
                action_code=action_code,
                priority=capability_speech_priority(schema.get("query_kind")),
                speak_text=speak_text,
                cancelable=True,
                persona_id=self.persona.persona_id,
                voice_profile_id=self.persona.voice_profile_id,
                metadata={
                    "source": "query_response",
                    "query_kind": schema.get("query_kind"),
                    **({"personality": personality} if personality else {}),
                    "persona_id": self.persona.persona_id,
                    "voice_profile_id": self.persona.voice_profile_id,
                },
            ),
            interaction_input_event=input_event,
            task_handle=task_handle,
        )


    def _build_personality_opportunity(self, state, input_event, task_handle):
        if not state.personality or (self._personality_dialogue.race_goal_due(state)
                and (self._active_envelope or self._pending_envelope or self.query_busy())):
            return None
        if self._attack_mode.opportunities.owns_overtake_announcement(state.personality):
            return None
        return self._personality_dialogue.opportunity(
            state, live=self.personality_live, event=input_event, task=task_handle,
            output_id=self._next_output_event_id, persona=self.persona)

    def _build_brake_point_assist_envelope(
        self,
        *,
        state: SessionState,
        interaction_input_event: dict[str, Any],
        task_handle: dict[str, Any],
    ) -> _SpeechEnvelope | None:
        reminder = self._brake_point_assist.maybe_build_reminder(state=state)
        if reminder is None:
            return None
        assist_snapshot = self._brake_point_assist.snapshot()
        return _SpeechEnvelope(
            job=SpeechJob(
                output_event_id=self._next_output_event_id(),
                interaction_session_id=str(interaction_input_event.get("interaction_session_id") or f"runtime:{state.session_uid}"),
                turn_id=str(interaction_input_event.get("turn_id") or f"turn:brake-assist:{state.session_uid}"),
                request_id=f"req:brake-assist:{state.session_uid}:{self._event_counter + 1}",
                snapshot_binding_id=str(interaction_input_event.get("snapshot_binding_id") or f"snap:{state.session_uid}:unknown"),
                source_kind="brake_point_assist",
                action_code=reminder.action_code,
                priority=93,
                speak_text=reminder.speak_text,
                cancelable=True,
                persona_id=self.persona.persona_id,
                voice_profile_id=self.persona.voice_profile_id,
                metadata={
                    "source": "brake_point_assist",
                    "target": reminder.target.to_dict(),
                    "countdown_value": reminder.countdown_value,
                    "assist_state": assist_snapshot,
                    "persona_id": self.persona.persona_id,
                    "voice_profile_id": self.persona.voice_profile_id,
                },
            ),
            interaction_input_event=interaction_input_event,
            task_handle=task_handle,
        )


    def _build_corner_gear_assist_envelope(
        self,
        *,
        state: SessionState,
        interaction_input_event: dict[str, Any],
        task_handle: dict[str, Any],
        allow_exit: bool,
    ) -> _SpeechEnvelope | None:
        reminder = self._corner_gear_assist.maybe_build_reminder(
            state=state, clip_duration=getattr(self.backend, "clip_duration", None),
            allow_exit=allow_exit, allow_timed_entry=allow_exit)
        if reminder is None:
            return None
        assist_snapshot = self._corner_gear_assist.snapshot()
        timed = reminder.target.phase == "exit" or reminder.target.entry_gear_by_m is not None
        return _SpeechEnvelope(
            job=SpeechJob(
                output_event_id=self._next_output_event_id(),
                interaction_session_id=str(interaction_input_event.get("interaction_session_id") or f"runtime:{state.session_uid}"),
                turn_id=str(interaction_input_event.get("turn_id") or f"turn:corner-gear:{state.session_uid}"),
                request_id=f"req:corner-gear:{state.session_uid}:{self._event_counter + 1}",
                snapshot_binding_id=str(interaction_input_event.get("snapshot_binding_id") or f"snap:{state.session_uid}:unknown"),
                source_kind="corner_gear_assist",
                action_code=reminder.action_code,
                priority=15 if timed else 91,
                speak_text=reminder.speak_text,
                cancelable=True,
                persona_id=self.persona.persona_id,
                voice_profile_id=self.persona.voice_profile_id,
                metadata={
                    "source": "corner_gear_assist",
                    "clip_seconds": reminder.clip_seconds,
                    "timed_gear_cue": timed,
                    "repeatable": not timed,
                    "target": reminder.target.to_dict(),
                    "assist_state": assist_snapshot,
                    "persona_id": self.persona.persona_id,
                    "voice_profile_id": self.persona.voice_profile_id,
                },
            ),
            interaction_input_event=interaction_input_event,
            task_handle=task_handle,
        )

    def _build_defence_envelope(self, state, decision, event, task):
        primary = decision.messages[0].code if decision.messages else "NONE"
        forecast = decision.debug.get("defence_forecast")
        meta = self._defence_radio.observe(
            state,
            decision,
            self._wing_completed,
            quiet=self._personality_dialogue.quiet,
        )
        for envelope, starting in ((self._pending_envelope, True), (self._active_envelope, False)):
            bound = envelope.job.metadata.get("defence_window") if envelope else None
            if not bound:
                continue
            now = state.raw.get("session_time_s")
            view, rear = rear_gap_view(state, bound["target"])
            geo = (relative_position(state.player, rear, state.raw.get("world_forward_dir") or {})
                   if rear and rear.car_index == bound["target"] else None)
            previous = envelope.rear_observation
            if previous is None and bound.get("rear_distance_m") is not None:
                previous = (bound["clock_s"], bound["rear_distance_m"])
            fresh = previous is not None and now is not None and 0 <= now - previous[0] <= .25
            distance = -geo[0] if geo else None
            converging = bool(fresh and distance is not None and 0 < distance < previous[1] - .05)
            tracker = self._defence_radio.pursuers.get(bound["target"])
            track_sample = tracker.pace.rear_sample if tracker else None
            track_closing = (bound.get("closing") and not bound.get("forecast")
                             and track_sample and track_sample[:2] == (bound["target"], now)
                             and track_sample[2] < bound["closing"]["distance_m"]
                             and tracker.pace.confirmed_track_closure)
            valid = defence_applicable(
                bound, state, primary, starting=starting, completed_wing=self._wing_completed,
                bridge_geometry=not starting and distance is None and (fresh or track_closing),
            )
            if not starting and distance is not None and now is not None:
                envelope.rear_observation = (now, distance)
            f = bound.get("forecast")
            if starting and bound.get("threats"):
                valid = valid and [m["target"] for m in bound["threats"]] == [
                    m["target"] for m in self._defence_radio.threats]
            if f and self._personality_dialogue.quiet:
                valid = False
            if valid and starting and f:
                valid = bool(forecast and forecast["recommended"] and forecast["id"] == f["id"])
            if valid and not starting:
                if envelope.playing_forecast is None:
                    envelope.playing_forecast = PlayingForecast(bound["clock_s"], bound["gap_s"])
                # An immediate alert needs current pressure, without a new corner forecast.
                current = (
                    forecast
                    if f
                    else (
                        {"id": "urgent", "recommended": True}
                        if view.player.gap_behind_s is not None
                        else None
                    )
                )
                if f and not (current and current["recommended"]) and view.player.gap_behind_s is not None:
                    # Do not clip a named sentence during a brief threshold fluctuation.
                    # A genuine missing-gap recovery still follows PlayingForecast's stricter contract.
                    continuity = envelope.playing_forecast
                    # A pursuer can stop gaining while still sitting on our gearbox.
                    # Keep this location cue if independent distance and timing agree.
                    initial_distance = bound.get("rear_distance_m")
                    close_behind = (distance is not None and initial_distance is not None
                                    and 0 < distance <= min(12, initial_distance - 2)
                                    and view.player.gap_behind_s <= .3)
                    if ((converging or close_behind) and (not current or current["id"] == f["id"])
                            and 0 < view.player.gap_behind_s <= bound["gap_s"] + .1):
                        continue
                    if (continuity.missing_at is None
                            and 0 <= state.raw["session_time_s"] - continuity.observed_s <= 0.5
                            and 0 < view.player.gap_behind_s <= min(0.6, bound["gap_s"] + 0.1)
                            and (not current or current["id"] == f["id"])):
                        continue
                valid = envelope.playing_forecast.supported(view, f or {"id": "urgent"}, current, rear=True)
            if valid:
                continue
            if starting:
                self._pending_envelope = None
                self._publish_transition(envelope, "cancel", "defence_context_changed")
            elif not envelope.job.metadata.get("cancel_requested"):
                try:
                    playing = self.backend.is_active(self._active_handle)
                except Exception:
                    playing = True
                if playing:
                    self._request_personality_stop(envelope, "defence_context_changed")
        if meta is None:
            return None
        f = meta["forecast"]
        line = defence_line(meta)
        if line is None:
            return None
        text, core, seconds = line
        meta.update(key_seconds=seconds, key_phrase=core, speech_deadline=meta["clock_s"] + meta["contact_s"])
        if not defence_applicable(meta, state, primary, completed_wing=self._wing_completed):
            return None
        text, personality = self._personality_dialogue.battle(state, "defence", meta, text)
        return _SpeechEnvelope(
            job=SpeechJob(
                output_event_id=self._next_output_event_id(),
                interaction_session_id=event.get("interaction_session_id") or f"runtime:{state.session_uid}",
                turn_id=event.get("turn_id") or "turn:defence",
                request_id=event.get("request_id") or "req:defence",
                snapshot_binding_id=event.get("snapshot_binding_id") or "snap:defence",
                source_kind="strategy_broadcast",
                action_code="DEFEND_WINDOW",
                priority=92,
                speak_text=text,
                cancelable=True,
                persona_id=self.persona.persona_id,
                voice_profile_id=self.persona.voice_profile_id,
                metadata={
                    "source": "strategy_broadcast",
                    "defence_window": meta,
                    **({"personality": personality} if personality else {}),
                    "repeatable": f is None and not meta.get("approach"),
                    "interrupt": primary == "DEFEND_WINDOW",
                    "semantic_subject": f"defence:{meta['target']}",
                },
            ),
            interaction_input_event=event,
            task_handle=task,
        )

    def _build_attack_mode_envelope(
        self,
        *,
        state: SessionState,
        decision: StrategyDecision,
        interaction_input_event: dict[str, Any],
        task_handle: dict[str, Any],
    ) -> _SpeechEnvelope | None:
        opportunities = self._attack_mode.opportunities
        heard = self._heard_resource_alerts.intersection(self._announced_episodes)
        cue = opportunities.observe(state, decision, completed_wing=self._wing_completed, heard_alerts=heard,
                                    clip_duration=getattr(self.backend, "clip_duration", None))
        decision.debug["attack_opportunity"] = opportunities.snapshot()
        if self._attack_mode.manages_opportunities(state, decision) or (cue is not None and cue.state == "outcome"):
            self._refresh_attack_advisories(state, decision)
            if cue is None or self.query_busy():
                return None
            if cue.state == "forming" and not self._attack_mode.status().enabled:
                return None
            # A withdrawal replaces stale attack advice. Defense and higher safety calls retain precedence.
            if decision.messages and decision.messages[0].code == "DEFEND_WINDOW":
                return None
            _, personality = self._personality_dialogue.personalize(state, cue.text, protected=True)
            reminder = AttackModeReminder(cue.text, {
                "forecast": "ATTACK_FORECAST", "forming": "ATTACK_MODE_FORMING", "actionable": "ATTACK_MODE_REMINDER",
                "withdrawal": "ATTACK_MODE_WITHDRAW", "outcome": "ATTACK_OUTCOME",
            }[cue.state], cue.state, {"attack_opportunity": cue.metadata, "repeatable": False,
                                     **({"personality": personality} if personality else {}), "semantic_subject": cue.metadata["id"]})
        else:
            reminder = self._attack_mode.maybe_build_reminder(state=state, decision=decision)
        if reminder is None:
            return None
        if reminder.action_code in {"ATTACK_MODE_FORMING", "ATTACK_MODE_REMINDER", "ATTACK_FORECAST"} and self.attack_deferred(state):
            return None
        assist_snapshot = self._attack_mode.snapshot()
        return _SpeechEnvelope(
            job=SpeechJob(
                output_event_id=self._next_output_event_id(),
                interaction_session_id=str(interaction_input_event.get("interaction_session_id") or f"runtime:{state.session_uid}"),
                turn_id=str(interaction_input_event.get("turn_id") or f"turn:attack-mode:{state.session_uid}"),
                request_id=f"req:attack-mode:{state.session_uid}:{self._event_counter + 1}",
                snapshot_binding_id=str(interaction_input_event.get("snapshot_binding_id") or f"snap:{state.session_uid}:unknown"),
                source_kind="attack_mode",
                action_code=reminder.action_code,
                priority=94 if reminder.reminder_type in {"attack", "actionable"} else 72,
                speak_text=reminder.speak_text,
                cancelable=True,
                persona_id=self.persona.persona_id,
                voice_profile_id=self.persona.voice_profile_id,
                metadata={
                    "source": "attack_mode",
                    "assist_state": assist_snapshot,
                    "reminder_type": reminder.reminder_type,
                    **dict(reminder.metadata or {}),
                    "persona_id": self.persona.persona_id,
                    "voice_profile_id": self.persona.voice_profile_id,
                },
            ),
            interaction_input_event=interaction_input_event,
            task_handle=task_handle,
        )

    def _refresh_attack_advisories(self, state, decision):
        code = decision.messages[0].code if decision.messages else "NONE"
        opportunities = self._attack_mode.opportunities

        def expired(envelope, *, starting):
            if envelope is None:
                return False
            metadata = envelope.job.metadata.get("attack_opportunity")
            if metadata is None:
                return False
            if "duel_id" in metadata:
                return not validate_attack_cue(metadata, state, code, starting=starting, completed_wing=self._wing_completed)
            if not starting and metadata["phase"] == "forecast":
                # A queued cue must always pass strict validation before it starts.
                if not validate_attack_cue(metadata, state, code, starting=False,
                                           single_gap=state.player.gap_ahead_s is None,
                                           completed_wing=self._wing_completed):
                    return True
                if envelope.playing_forecast is None:
                    envelope.playing_forecast = PlayingForecast(metadata["observed_s"], metadata["forecast"]["gap_s"])
                return not envelope.playing_forecast.supported(state, metadata, decision.debug.get("attack_forecast"))
            return (not opportunities.still_current(metadata, starting=starting)
                    or not validate_attack_cue(metadata, state, code, starting=starting,
                                               completed_wing=self._wing_completed))

        pending = self._pending_envelope
        if expired(pending, starting=True):
            self._pending_envelope = None
            self._publish_transition(pending, "cancel", "attack_context_changed")
        active = self._active_envelope
        if expired(active, starting=False):
            # A physically completed cue will be consumed by the normal completion poll.
            try:
                playing = self.backend.is_active(self._active_handle)
            except Exception:
                playing = True
            if playing:
                self._request_personality_stop(active, "attack_context_changed")


