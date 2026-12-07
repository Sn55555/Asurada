"""Use TV lines for a live query only when the question and telemetry support the line."""

import math
import re

from .assessment import assess_fuel, valid_percentage
from .tv_dialogue import tv_dialogue_line
from .wheel_telemetry import tyre_alert, tyre_damage_values, tyre_wear_report

FUEL_UNKNOWN = "tv28-068915"
CAR_OK = "tv02-123043"
TYRES_OK = "tv07-108257"
GAP = "tv36-080295"
POSITION = "tv07-091524"


def race_position(state):
    rank = state.player.position
    if (state.raw.get("timing_mode") == "race_like" and type(rank) is int
            and 1 <= rank <= 22):
        return rank
    return None


def _position_words(rank):
    # Hayato asks the question at the start of this card. Asurada gives the
    # number after Hayato asks again; the anchor itself is a different reply.
    turn = next((turn for turn in tv_dialogue_line(POSITION).turns
                 if turn.start_ms == 918430 and turn.speaker == "阿斯拉达"), None)
    if turn is None or "十七" not in turn.chinese or "十七" not in turn.japanese:
        return None
    if rank == 17:
        return turn.chinese, turn.japanese
    return turn.chinese.replace("十七", str(rank)), turn.japanese.replace("十七", str(rank))


def _fuel_unknown_words():
    line = tv_dialogue_line(FUEL_UNKNOWN)
    # The second sentence is about Hayato's talent and has no bearing on fuel.
    return tuple(text.partition("。")[0] + "。" for text in (line.chinese, line.japanese))


def query_phrases():
    for line_id in (CAR_OK, TYRES_OK):
        line = tv_dialogue_line(line_id)
        yield line_id, line.chinese, line.japanese
    yield FUEL_UNKNOWN, *_fuel_unknown_words()
    for rank in range(1, 23):
        words = _position_words(rank)
        if words:
            yield POSITION, *words


def _words(line_id, use, zh, ja):
    return dict(tv_dialogue_id=line_id, tv_dialogue_use=use, tv_dialogue_zh=zh, tv_dialogue_ja=ja)


def _exact(line_id):
    line = tv_dialogue_line(line_id)
    return _words(line_id, "exact", line.chinese, line.japanese)


def _all_zero(values):
    return all(valid_percentage(value) == 0 for value in values)


def _no_car_damage(raw):
    # PacketSnapshot defaults individual scalars to zero. Require a complete
    # observation before applying the original whole-car all-clear.
    for field in ("tyres_damage_pct", "brakes_damage_pct", "tyre_blisters_pct"):
        wheels = tyre_damage_values(raw.get(field))
        if len(wheels) != 4 or not _all_zero(wheels.values()):
            return False
    wings = raw.get("wing_damage_pct")
    engine = raw.get("engine_components_damage_pct")
    if not isinstance(wings, dict) or not isinstance(engine, dict):
        return False
    parts = [raw.get(key) for key in ("floor_damage_pct", "diffuser_damage_pct", "sidepod_damage_pct",
                                      "gearbox_damage_pct", "engine_damage_pct")]
    parts.extend(wings.get(key) for key in ("front_left", "front_right", "rear"))
    parts.extend(engine.get(key) for key in ("mguh", "energy_store", "control_electronics",
                                             "ice", "mguk", "turbo_charger"))
    return (_all_zero(parts)
            and all(raw.get(key) is False for key in ("engine_blown", "engine_seized", "drs_fault", "ers_fault"))
            and tyre_alert(raw.get("tyres_damage_pct"), raw.get("tyres_wear_pct")) is None)


def _tyre_words(state, question):
    damage = tyre_damage_values(state.raw.get("tyres_damage_pct"))
    blisters = tyre_damage_values(state.raw.get("tyre_blisters_pct"))
    if (len(damage) != 4 or not _all_zero(damage.values())
            or len(blisters) != 4 or not _all_zero(blisters.values())):
        return None
    line = tv_dialogue_line(TYRES_OK)
    if re.fullmatch(r"(?:现在)?(?:我(?:的)?|这(?:套|条))?(?:轮胎|胎)(?:有(?:没有)?|是否)?(?:损伤|受损|损坏|坏了)(?:了|吗|没)?", question):
        return _exact(TYRES_OK)
    if not re.fullmatch(r"(?:现在|目前)?(?:我(?:的)?|这套)?(?:轮胎|胎)(?:现在|目前)?(?:情况|状态|磨损)?(?:如何|怎么样|多少|呢)", question):
        return None
    wheels = tyre_damage_values(state.raw.get("tyres_wear_pct"))
    wear = valid_percentage(state.player.tyre.wear_pct)
    if (len(wheels) != 4 or wear is None or abs(sum(wheels.values()) / 4 - wear) > .1
            or tyre_alert(state.raw.get("tyres_damage_pct"), state.raw.get("tyres_wear_pct"))):
        return None
    return _words(TYRES_OK, "telemetry", tyre_wear_report(state.player.tyre, wheels) + line.chinese,
                  tyre_wear_report(state.player.tyre, wheels, "ja") + line.japanese)


def _gap_words(state, kind, question):
    front = kind == "front_gap"
    target = "前车" if front else "后车"
    if not re.fullmatch(rf"(?:我)?(?:现在|目前)?(?:和|离|跟|与|距离|那)?{target}(?:现在|还|有)?(?:的)?"
                        r"(?:差(?:了)?(?:几秒|多少秒?|多少)|有多远|多近|多远|差距(?:是)?多少|呢)", question):
        return None
    player = state.player
    gap = player.gap_ahead_s if front else player.gap_behind_s
    confidence = player.gap_confidence_ahead if front else player.gap_confidence_behind
    if (confidence != "high" or type(gap) not in (int, float)
            or not math.isfinite(gap) or gap <= 0):
        return None
    line = tv_dialogue_line(GAP)
    if "23.05" not in line.chinese or "二十三・〇五" not in line.japanese:
        return None
    value = f"{gap:.3f}".rstrip("0").rstrip(".")
    return _words(GAP, "telemetry", line.chinese.replace("23.05", value),
                  line.japanese.replace("二十三・〇五", value))


def race_query_words(state, kind, question):
    """Return bilingual speech metadata or leave the domain's full answer in place."""
    if kind == "tv_race_information":
        from .tv_race_integration import reviewed_answer
        return reviewed_answer(state, question)
    question = re.sub(r"[\s，。！？、,.!?]", "", question).removeprefix("阿斯拉达")
    if any(word in question for word in ("顺便", "另外", "以及", "还有个", "同时", "如果", "上一圈", "上圈", "刚才", "上次")):
        return None
    if kind == "race_position":
        rank = race_position(state)
        words = _position_words(rank) if rank is not None else None
        if words:
            return {**_words(POSITION, "telemetry", *words), "tv_dialogue_turn_start_ms": 918430}
    elif (kind == "damage_status" and re.fullmatch(
            r"(?:现在|目前)?(?:我(?:的|们的)?|这辆|这台|整)?(?:赛车|车)(?:有(?:没有)?|是否|有没有)?(?:受损|损坏|损伤|坏了)(?:了|吗|没)?|"
            r"(?:现在|目前)?(?:整车损伤|车损)(?:情况|状况)?(?:如何|怎么样|呢)?", question)
          and _no_car_damage(state.raw)):
        return _exact(CAR_OK)
    elif kind == "tyre_status":
        return _tyre_words(state, question)
    elif kind in ("front_gap", "rear_gap"):
        return _gap_words(state, kind, question)
    elif kind in ("fuel_status", "fuel_management_advice"):
        if assess_fuel(state).verdict == "unavailable" and re.search("够|跑完|到终点|撑|省油", question):
            return _words(FUEL_UNKNOWN, "excerpt", *_fuel_unknown_words())
    return None
