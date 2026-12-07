from __future__ import annotations

import json
import math
import os
import tempfile
from dataclasses import asdict, dataclass, field, replace
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from .input_quality import valid_input
from .models import SessionState
from .paths import RUNTIME_ROOT
from .radio_turns import layout_matches_frame, verified_turns
from .track_model import TrackProfile, load_track_profile


GEAR_ENABLED = ("档位建议已开启。", "ギア案内はオンだ。")
GEAR_DISABLED = ("档位建议已关闭。", "ギア案内はオフだ。")
GEAR_UNAVAILABLE = ("当前赛道暂无档位建议。", "このコースのギア案内データはまだない。")


def gear_reference_words(gear: int, *, number: int | None = None) -> tuple[str, str]:
    corner_zh = f"T{number}，" if number is not None else ""
    corner_ja = f"第{number}コーナー、" if number is not None else ""
    return f"{corner_zh}入弯{gear}档。", f"{corner_ja}進入、{gear}速。"


def gear_preview_words(entry: int, exit_gear: int) -> tuple[str, str]:
    if entry == exit_gear:
        return f"入弯出弯均用{entry}档。", f"進入も出口も{entry}速。"
    return f"入弯{entry}档，出弯{exit_gear}档。", f"進入は{entry}速、出口は{exit_gear}速。"


@dataclass(frozen=True)
class CornerGearAssistTarget:
    track: str
    corner_name: str
    apex_distance_m: float
    trigger_distance_m: float
    recommended_gear: int
    phase: str = "entry"
    braking_start_m: float | None = None
    exit_shift_m: float | None = None
    entry_gear_by_m: float | None = None
    approach_kph: float | None = None
    earliest_m: float = 0.
    reference_only: bool = False
    exit_preview_gear: int | None = None
    spoken_turn_number: int | None = None

    @property
    def words(self) -> str:
        if self.exit_preview_gear is not None:
            return gear_preview_words(self.recommended_gear, self.exit_preview_gear)[0]
        if self.phase == "exit":
            return f"出弯用{self.recommended_gear}档。"
        if self.reference_only:
            return gear_reference_words(self.recommended_gear, number=self.spoken_turn_number)[0]
        return f"{self.corner_name}，{self.recommended_gear}档。"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CornerGearAssistState:
    mode: str = "off"
    track: str | None = None
    lap_number: int | None = None
    session_uid: str | None = None
    session_epoch: int | None = None
    announced_target_keys: list[str] = field(default_factory=list)
    last_target_name: str | None = None
    last_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class CornerGearAssistControlResult:
    enabled: bool
    speak_text: str
    reason: str


@dataclass(frozen=True)
class CornerGearAssistReminder:
    speak_text: str
    action_code: str
    target: CornerGearAssistTarget
    clip_seconds: float | None = None


def entry_gear_actionable(state, target, seconds, *, frame_age=0.):
    """Budget the full recording and driver reaction before the calibrated action."""
    if state is None or not -.000501 <= frame_age <= .75:
        return False
    # Stored timestamps round to milliseconds; a fresh frame can appear half a millisecond ahead.
    frame_age = max(0., frame_age)
    raw = state.raw
    gear = raw.get("gear")
    distance, speed = state.player.lap_distance_m, state.player.speed_kph
    throttle = valid_input("throttle", raw.get("throttle"))
    brake = valid_input("brake", raw.get("brake"))
    reference_speed = target.get("approach_kph")
    if distance is None:
        distance = raw.get("lap_distance_m")
    pit = state.player.pit_status or raw.get("pit_status")
    flag = raw.get("marshal_zone_flag")
    legacy_green = (reference_speed is not None and "marshal_zone_flag" not in raw
                    and raw.get("pit_status_code") == 0 and raw.get("pit_status") == "NONE")
    if (state.safety_car != "NONE" or (flag not in (0, 1) and not legacy_green)
            or raw.get("session_paused") or pit not in ("NONE", "TIME_TRIAL")
            or raw.get("pit_status_code", 0) != 0 or raw.get("result_status") in (3, 4, 5, 6, 7)
            or type(gear) is not int or not 1 <= gear <= 8 or gear == target["recommended_gear"]
            or throttle is None or brake is None
            or (reference_speed is None and (throttle < .2 or brake > .05))
            or type(distance) not in (int, float) or not math.isfinite(distance) or distance < 0
            or type(speed) not in (int, float) or not math.isfinite(speed) or speed <= 0
            or type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds <= 0):
        return False
    if distance < target.get("earliest_m", 0.):
        return False
    remaining = target["entry_gear_by_m"] - distance

    if reference_speed is not None:
        if raw.get("pit_lane_timer_active") or raw.get("track_status") in (3, 4, "YELLOW", "RED"):
            return False
        if getattr(state, "weather", None) in ("LightRain", "HeavyRain", "Storm") or raw.get("current_lap_invalid"):
            return False
        if (target.get("reference_only") or target.get("exit_preview_gear") is not None) and brake > .10:
            return False
        metres_per_second = max(speed, reference_speed) / 3.6
        lead = seconds + frame_age
        return metres_per_second * (lead + .4) <= remaining <= metres_per_second * (lead + 1.0)

    def travel(time_s):
        # The measured 0.5 s acceleration peaks below 13 m/s² on the T6–T7 approach.
        return speed / 3.6 * time_s + .5 * 13.0 * time_s**2
    lead = seconds + frame_age
    return travel(lead + .4) <= remaining <= travel(lead + .8)


def exit_gear_actionable(state, target, clip_seconds):
    """Require the release of the brake, power coming back and time for the entire call."""
    if state is None or type(clip_seconds) not in (int, float) or not math.isfinite(clip_seconds) or clip_seconds <= 0:
        return False
    raw = state.raw
    distance = state.player.lap_distance_m
    speed = state.player.speed_kph
    gear = raw.get("gear")
    brake = valid_input("brake", raw.get("brake"))
    throttle = valid_input("throttle", raw.get("throttle"))
    if (state.safety_car != "NONE" or raw.get("session_paused")
            or raw.get("marshal_zone_flag") not in (0, 1)
            or state.player.pit_status not in ("NONE", "TIME_TRIAL")
            or raw.get("pit_status_code", 0) != 0 or raw.get("result_status") in (3, 4, 5, 6, 7)
            or type(gear) is not int or gear + 1 != target["recommended_gear"]
            or brake is None or brake > .05 or throttle is None or throttle < .15
            or type(distance) not in (int, float) or not math.isfinite(distance)
            or type(speed) not in (int, float) or not math.isfinite(speed) or speed <= 0):
        return False
    # Include 0.4 s for the driver and allow for acceleration during the message.
    lead = clip_seconds + .4
    runway = speed / 3.6 * lead + .5 * 6.0 * lead**2
    return target["apex_distance_m"] - 30 <= distance <= target["exit_shift_m"] - runway


class CornerGearAssistController:
    def __init__(self) -> None:
        self._state = CornerGearAssistState()
        self._state_path = self._resolve_state_path()
        self._load_state()

    def enable(self, *, state: SessionState) -> CornerGearAssistControlResult:
        self._load_state()
        profile = load_track_profile(state.track)
        if profile is None or not self._build_targets(profile):
            self._state = CornerGearAssistState(mode="off", last_reason="track_profile_unavailable")
            self._persist_state()
            return CornerGearAssistControlResult(
                enabled=False,
                speak_text=GEAR_UNAVAILABLE[0],
                reason="track_profile_unavailable",
            )
        self._state = CornerGearAssistState(
            mode="on",
            track=state.track,
            lap_number=state.lap_number,
            session_uid=state.session_uid,
            session_epoch=state.session_epoch,
            announced_target_keys=[],
            last_reason="enabled",
        )
        self._persist_state()
        return CornerGearAssistControlResult(
            enabled=True,
            speak_text=GEAR_ENABLED[0],
            reason="enabled",
        )

    def disable(self) -> CornerGearAssistControlResult:
        self._load_state()
        self._state = CornerGearAssistState(mode="off", last_reason="disabled")
        self._persist_state()
        return CornerGearAssistControlResult(
            enabled=False,
            speak_text=GEAR_DISABLED[0],
            reason="disabled",
        )

    def status(self) -> CornerGearAssistControlResult:
        self._load_state()
        if self._state.mode != "on":
            return CornerGearAssistControlResult(
                enabled=False,
                speak_text=GEAR_DISABLED[0],
                reason="off",
            )
        return CornerGearAssistControlResult(
            enabled=True,
            speak_text=GEAR_ENABLED[0],
            reason="on",
        )

    def snapshot(self) -> dict[str, Any]:
        self._load_state()
        return self._state.to_dict()

    def maybe_build_reminder(self, *, state: SessionState, clip_duration: Callable | None = None,
                             allow_exit: bool = True, allow_timed_entry: bool = True) -> CornerGearAssistReminder | None:
        self._load_state()
        if self._state.mode != "on":
            return None
        profile = load_track_profile(state.track)
        if profile is None or not layout_matches_frame(profile, state.raw):
            return None
        lap_distance_m = self._lap_distance_m(state)
        if lap_distance_m is None or not 0 <= lap_distance_m < profile.lap_length_m:
            return None
        self._roll_state_for_lap(state=state)
        targets = self._build_targets(profile)
        if not targets:
            return None
        best = None
        for target in targets:
            target_key = self._target_key(target=target, lap_number=state.lap_number)
            if target_key in self._state.announced_target_keys:
                continue
            distance_ahead = self._distance_ahead(
                lap_length_m=profile.lap_length_m,
                current_distance_m=lap_distance_m,
                target_distance_m=target.apex_distance_m,
            )
            seconds = None
            if target.phase == "exit":
                if not allow_exit or not target.apex_distance_m - 30 <= lap_distance_m < target.exit_shift_m:
                    continue
                seconds = clip_duration(target.words) if clip_duration else None
                if not exit_gear_actionable(state, target.to_dict(), seconds):
                    continue
                distance_ahead = target.exit_shift_m - lap_distance_m
            elif target.entry_gear_by_m is not None:
                if not allow_timed_entry or lap_distance_m >= target.entry_gear_by_m:
                    continue
                seconds = clip_duration(target.words) if clip_duration else None
                if not entry_gear_actionable(state, target.to_dict(), seconds):
                    continue
                distance_ahead = target.entry_gear_by_m - lap_distance_m
            else:
                trigger = target.trigger_distance_m
                if target.braking_start_m is not None:
                    if state.raw.get("gear") == target.recommended_gear:
                        continue
                    seconds = clip_duration(target.words) if clip_duration else None
                    if seconds and state.player.speed_kph > 0:
                        trigger = max(trigger, target.apex_distance_m - target.braking_start_m
                                      + state.player.speed_kph / 3.6 * (seconds + .8))
                if not 0 < distance_ahead <= trigger:
                    continue
            if best is None or distance_ahead < best[0]:
                best = (distance_ahead, target, seconds)
        if best is None:
            return None
        _, target, seconds = best
        target_key = self._target_key(target=target, lap_number=state.lap_number)
        self._state.announced_target_keys.append(target_key)
        self._state.last_target_name = target.corner_name
        self._state.last_reason = "announced"
        self._persist_state()
        return CornerGearAssistReminder(
            speak_text=target.words,
            action_code=("CORNER_EXIT_GEAR_" if target.phase == "exit" else "CORNER_GEAR_")
            + target.corner_name.replace('/', '_').replace(' ', '_').upper(),
            target=target,
            clip_seconds=seconds,
        )

    def _resolve_state_path(self) -> Path:
        raw_value = os.getenv("ASURADA_CORNER_GEAR_ASSIST_STATE_PATH")
        if raw_value:
            return Path(raw_value).expanduser().resolve()
        return RUNTIME_ROOT / "corner_gear_assist_state.json"

    def _load_state(self) -> None:
        try:
            payload = json.loads(self._state_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            return
        if not isinstance(payload, dict):
            return
        self._state = CornerGearAssistState(
            mode=str(payload.get("mode") or "off"),
            track=(None if payload.get("track") is None else str(payload.get("track"))),
            lap_number=self._int_or_none(payload.get("lap_number")),
            session_uid=payload.get("session_uid"),
            session_epoch=self._int_or_none(payload.get("session_epoch")),
            announced_target_keys=[str(item) for item in (payload.get("announced_target_keys") or []) if item is not None],
            last_target_name=(None if payload.get("last_target_name") is None else str(payload.get("last_target_name"))),
            last_reason=(None if payload.get("last_reason") is None else str(payload.get("last_reason"))),
        )

    def _persist_state(self) -> None:
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=self._state_path.parent,
            prefix=f"{self._state_path.stem}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            handle.write(json.dumps(self._state.to_dict(), ensure_ascii=False))
            temp_path = Path(handle.name)
        temp_path.replace(self._state_path)

    def _roll_state_for_lap(self, *, state: SessionState) -> None:
        if (self._state.track, self._state.lap_number, self._state.session_uid, self._state.session_epoch) != (
                state.track, state.lap_number, state.session_uid, state.session_epoch):
            self._state.track = state.track
            self._state.lap_number = state.lap_number
            self._state.session_uid = state.session_uid
            self._state.session_epoch = state.session_epoch
            self._state.announced_target_keys = []
            self._state.last_target_name = None
            self._state.last_reason = "lap_reset"
            self._persist_state()

    def _build_targets(self, profile: TrackProfile) -> list[CornerGearAssistTarget]:
        return list(self._layout_targets(profile.track, profile.lap_length_m))

    @staticmethod
    @lru_cache(maxsize=64)
    def _layout_targets(track, length):
        targets = []
        for row in verified_turns(track, length):
            target = CornerGearAssistTarget(
                track=track, corner_name=f"T{row['number']}", apex_distance_m=row["apex_m"],
                trigger_distance_m=135.0 if row.get("braking_start_m") else 0.,
                recommended_gear=row["gear"], entry_gear_by_m=row.get("entry_gear_by_m"),
                braking_start_m=row.get("braking_start_m"), approach_kph=row.get("approach_kph"),
                earliest_m=row.get("earliest_m", 0.), reference_only=row.get("reference_only", False),
                spoken_turn_number=row["number"] if row.get("announce_turn") else None)
            if row.get("exit_preview_gear") is not None:
                targets.append(replace(target, exit_preview_gear=row["exit_preview_gear"]))
            if not row.get("exit_preview_required"):
                targets.append(target)
            if row.get("exit_gear") is not None:
                targets.append(replace(target, phase="exit", recommended_gear=row["exit_gear"],
                                       braking_start_m=None, entry_gear_by_m=None, approach_kph=None,
                                       exit_shift_m=row["exit_shift_m"]))
        return tuple(targets)

    def _lap_distance_m(self, state: SessionState) -> float | None:
        try:
            player_lap_distance = getattr(state.player, "lap_distance_m", None)
            if player_lap_distance is not None:
                return float(player_lap_distance)
            raw_value = state.raw.get("lap_distance_m")
            return None if raw_value is None else float(raw_value)
        except (TypeError, ValueError):
            return None

    def _distance_ahead(self, *, lap_length_m: float, current_distance_m: float, target_distance_m: float) -> float:
        delta = float(target_distance_m) - float(current_distance_m)
        if delta < 0.0:
            delta += float(lap_length_m)
        return delta

    def _target_key(self, *, target: CornerGearAssistTarget, lap_number: int) -> str:
        base = f"{lap_number}:{target.corner_name}"
        return base + ":exit" if target.phase == "exit" else base

    def _int_or_none(self, value: Any) -> int | None:
        try:
            return None if value is None else int(value)
        except (TypeError, ValueError):
            return None
