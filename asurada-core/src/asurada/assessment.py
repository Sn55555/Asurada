"""Shared domain facts. Presentation and inference consume the same verdict."""
from __future__ import annotations

from .race_control import race_control_active, normalize_race_control

from dataclasses import asdict, dataclass
import math
import hashlib
from decimal import Decimal
import json
from typing import Any
from .models import SessionState, AssessmentResult, StateAssessment
from .config import StrategyThresholds

DOMAIN_RULE_VERSION = 'domain-v7'


def _finite_number(value: Any) -> float | None:
    # Normalized telemetry must contain numbers, never bool or numeric text.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _nonnegative(value: Any) -> float | None:
    number = _finite_number(value)
    return number if number is not None and number >= 0 else None


def valid_percentage(value: Any) -> float | None:
    number = _nonnegative(value)
    return number if number is not None and number <= 100 else None


def remaining_fuel_distance_laps(state: SessionState) -> float | None:
    if state.raw.get("fuel_race_distance_known") is False:
        return None
    if state.total_laps <= 0 or not 1 <= state.lap_number <= state.total_laps:
        return None
    remaining = state.total_laps - state.lap_number + 1
    raw = state.raw
    distance = _finite_number(raw.get("fuel_lap_distance_m", raw.get("lap_distance_m")))
    if distance is None or distance <= 0:
        return float(remaining)
    length = _nonnegative(raw.get("track_length_m"))
    if length is None and "track_length_m" not in raw and state.lap_number > 1:
        # Older recordings carry both distances but omit the session's track length.
        total = _nonnegative(raw.get("total_distance_m"))
        if total is not None:
            length = (total - distance) / (state.lap_number - 1)
    if length is None or length <= 0 or distance > length + 1:
        return float(remaining)
    return remaining - min(distance / length, 1.0)


def _laps_phrase(margin: float, language: str) -> str:
    if margin == 0:
        return "刚好够。" if language == "zh" else "過不足はない。"
    value = f"{abs(margin):.1f}"
    if value == "0.0":
        if language == "zh":
            return "余量不到 0.1 圈。" if margin > 0 else "缺口不到 0.1 圈。"
        return "余裕は0.1周未満だ。" if margin > 0 else "不足は0.1周未満だ。"
    if language == "zh":
        return f"多 {value} 圈。" if margin > 0 else f"差 {value} 圈。"
    return f"{value}周の余裕がある。" if margin > 0 else f"{value}周分足りない。"


@dataclass(frozen=True)
class FuelAssessment:
    verdict: str
    source: str
    quality: str
    remaining_race_laps: float | None
    estimated_fuel_laps: float | None
    margin_laps: float | None
    tank_ratio: float | None
    fuel_kg: float | None
    mfd_margin_laps: float | None
    pace_margin_laps: float | None
    pace_source: str | None
    rule_version: str = "fuel-v4"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def describe(self, language: str = "zh") -> str:
        zh = language == "zh"
        if self.source == "tank_ratio" and self.verdict == "critical":
            return "油箱已空。" if zh else "燃料は空だ。"
        parts = []
        if self.mfd_margin_laps is not None:
            parts.append(("仪表显示，" if zh else "メーターでは、") + _laps_phrase(self.mfd_margin_laps, language))
        if self.pace_margin_laps is not None:
            if self.pace_source == "recent_three_laps":
                prefix = "照最近三圈的用油，预计" if zh else "直近3周の消費量で走れば、"
            else:
                prefix = "照这段的平均用油，预计" if zh else "ここまでの平均消費量で走れば、"
            parts.append(prefix + _laps_phrase(self.pace_margin_laps, language))
        if parts:
            return "".join(parts)
        if self.tank_ratio is not None:
            if zh:
                return f"油箱剩余 {self.tank_ratio * 100:.1f}%，还算不出够不够跑到终点。"
            return f"燃料は{self.tank_ratio * 100:.1f}パーセント。最後まで走れるかはまだ判断できない。"
        return ("燃油数据不足，暂不能可靠判断是否需要省油或能否覆盖剩余赛程。" if zh
                else "燃料データが足りない。節約が必要か、残りの距離を走り切れるかはまだ判断できない。")


def assess_fuel(state: SessionState) -> FuelAssessment:
    raw = state.raw
    remaining = remaining_fuel_distance_laps(state)
    tank = _nonnegative(raw.get("fuel_in_tank"))
    capacity = _nonnegative(raw.get("fuel_capacity"))
    ratio = tank / capacity if tank is not None and capacity and tank <= capacity else None
    mfd = None
    endurance = None
    pace_source = None
    # Older normalized fixtures omit mode. Known non-race sessions have no finish budget.
    mode = raw.get("timing_mode")
    race_timing = (mode in (None, "unknown", "race_like")
                   and raw.get("result_status") in (None, 2)
                   and not raw.get("session_paused"))
    if mode in (None, "unknown"):
        session_name = str(raw.get("session_type") or "").lower()
        race_timing = race_timing and not any(name in session_name for name in ("practice", "qualifying", "time trial", "result"))
    if not race_timing:
        remaining = None
    if race_timing and remaining is not None:
        mfd = _finite_number(raw.get("raw_fuel_laps_remaining"))
        if mfd == 0 and raw.get("fuel_laps_remaining_source") == "raw_protocol_fallback":
            # The old assembler also wrote zero for a missing protocol field.
            mfd = None
        endurance = _nonnegative(raw.get("recent_fuel_endurance_laps"))
        if endurance is not None:
            pace_source = "recent_three_laps"
        elif raw.get("fuel_laps_remaining_source") == "derived_from_sample_consumption" and state.lap_number > 1:
            # Older normalized snapshots store the source-tagged estimate only on player.
            endurance = _nonnegative(raw.get("derived_fuel_laps_remaining", state.player.fuel_laps_remaining))
            if endurance is not None:
                pace_source = "derived_from_sample_consumption"
    pace = endurance - remaining if endurance is not None else None
    margin = mfd if mfd is not None else pace
    if race_timing and remaining is not None and tank == 0 and capacity:
        source, quality, verdict = "tank_ratio", "observed", "critical"
        endurance = pace = pace_source = margin = None
    elif mfd is not None:
        source, quality = "game_mfd", "observed"
        verdict = "critical" if mfd < 0 else "stable"
    elif pace is not None:
        source, quality = pace_source, "estimated"
        verdict = "critical" if pace < 0 else "stable"
    elif ratio is not None:
        source, quality, verdict = "tank_ratio", "partial", "unavailable"
    else:
        source, quality, verdict = "unavailable", "unavailable", "unavailable"
    return FuelAssessment(verdict, source, quality, remaining, endurance, margin, ratio,
                          tank, mfd, pace, pace_source)


def snapshot_id(state: SessionState) -> str:
    payload = {"session_uid": state.session_uid, "epoch": state.session_epoch,
               "timestamp": state.source_timestamp_ms, "track": state.track,
               "lap": state.lap_number, "total": state.total_laps,
               "weather": state.weather, "safety_car": state.safety_car,
               "player": asdict(state.player), "rivals": [asdict(item) for item in state.rivals], "raw": state.raw}
    def canonical(value: Any) -> Any:
        if isinstance(value, bool) or value is None:
            return value
        if isinstance(value, (int, float)):
            # Preserve large integers exactly while equating 247 and 247.0.
            number = Decimal(str(value))
            if number == 0:
                number = Decimal(0)
            return ["number", str(number.normalize())]
        if isinstance(value, dict):
            return ["object", {str(key): canonical(item) for key, item in value.items()}]
        if isinstance(value, (list, tuple)):
            return ["array", [canonical(item) for item in value]]
        return ["scalar", value]
    return hashlib.sha256(json.dumps(canonical(payload), sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def assess_domain(state: SessionState, thresholds: StrategyThresholds | None = None) -> AssessmentResult:
    binding = snapshot_id(state)
    cached = state.assessment
    if cached is not None and cached.rule_version == DOMAIN_RULE_VERSION and cached.snapshot_id == binding and (thresholds is None or cached.thresholds == asdict(thresholds)):
        return cached
    if thresholds is None:
        thresholds = StrategyThresholds(**cached.thresholds) if cached is not None else StrategyThresholds()
    player = state.player
    fuel = assess_fuel(state)
    wear = valid_percentage(player.tyre.wear_pct)
    ers = valid_percentage(player.ers_pct)
    ahead, behind = _nonnegative(player.gap_ahead_s), _nonnegative(player.gap_behind_s)
    labels = StateAssessment(
        fuel_state=fuel.verdict,
        tyre_state="unavailable" if wear is None else "box_now" if wear >= thresholds.tyre_wear_box else "manage" if wear >= thresholds.tyre_wear_warn else "stable",
        ers_state="unavailable" if ers is None else "low" if ers <= thresholds.ers_low_pct else "stable",
        race_state="unavailable" if normalize_race_control(state.safety_car) is None else "controlled" if race_control_active(state.safety_car) else "green",
        attack_state="unavailable" if ahead is None else "available" if player.drs_available and ahead <= thresholds.rival_gap_attack else "closed",
        defend_state="unavailable" if behind is None else "urgent" if behind <= thresholds.rival_gap_defend else "clear",
        dynamics_state="unstable" if "unstable" in player.status_tags else "unavailable" if "unavailable" in player.status_tags else "stable",
    )
    state.assessment = AssessmentResult(binding, DOMAIN_RULE_VERSION, labels, fuel.to_dict(), asdict(thresholds))
    return state.assessment
