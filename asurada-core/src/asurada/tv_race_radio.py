"""TV dialogue used for confirmed events on the race radio."""

from functools import lru_cache

from .personality_runtime import RACE_SESSIONS
from .tv_dialogue import tv_dialogue_line


GRID_START_CONTACT = "GRID_START_CONTACT"
_EVENT_LINES = {
    "grid_start": "tv18-059462",
    "fastest_lap": "tv03-104033",
    "minor_offtrack": "tv28-031734",
    "pit_insist": "tv23-069262",
}


@lru_cache(maxsize=None)
def _wording(kind):
    line = tv_dialogue_line(_EVENT_LINES[kind])
    if kind == "grid_start":
        return line.line_id, line.chinese, line.japanese, "exact"
    if kind == "fastest_lap":
        # The first sentence answers Hayato's preceding question in episode 3.
        # Only the second is a standalone report of the driver's best lap.
        zh = line.chinese.split("。", 1)[1]
        ja = line.japanese.split("。", 1)[1]
        return line.line_id, zh, ja, "excerpt"
    if kind == "minor_offtrack":
        return line.line_id, "刚才跑宽了。" + line.chinese, "今のは外に膨らんだ。" + line.japanese, "adapted"
    return line.line_id, "轮胎磨损还是偏高。" + line.chinese, "タイヤの摩耗はまだ大きい。" + line.japanese, "adapted"


def race_radio_phrases():
    for kind in _EVENT_LINES:
        line_id, zh, ja, _ = _wording(kind)
        yield line_id, zh, ja


def in_first_stop_window(state):
    window = state.raw.get("shadow_session")
    if not isinstance(window, dict) or state.raw.get("num_pit_stops") != 0:
        return False
    ideal, latest = window.get("ideal"), window.get("latest")
    return (type(ideal) is int and type(latest) is int
            and 1 <= ideal <= state.lap_number <= latest < state.total_laps)


def grid_lights_current(state, *, first_only):
    raw = state.raw
    detail = raw.get("event_detail")
    lights = detail.get("num_lights") if isinstance(detail, dict) else None
    if (raw.get("event_code") != "STLG" or type(lights) is not int
            or not 1 <= lights <= (1 if first_only else 5)
            or raw.get("session_type") not in RACE_SESSIONS or state.lap_number != 1
            or raw.get("pit_status_code") != 0 or raw.get("result_status") != 2
            or raw.get("session_paused") or state.safety_car != "NONE"
            or raw.get("marshal_zone_flag") in (3, 4) or state.player.speed_kph != 0):
        return False
    return state.player.position > 0 and any(
        rival.car_index != state.player.car_index and rival.position > 0 and rival.lap == 1
        and abs(rival.position - state.player.position) == 1
        and rival.speed_kph == 0 and rival.pit_status == "NONE" and "not_racing" not in rival.status_tags
        for rival in state.rivals
    )


def race_radio_line(kind, fallback):
    if kind not in _EVENT_LINES:
        return fallback, {}
    line_id, zh, _, use = _wording(kind)
    metadata = {"tv_dialogue_id": line_id, "tv_dialogue_use": use}
    if fallback:
        metadata["tv_fallback_text"] = fallback
    return zh, metadata
