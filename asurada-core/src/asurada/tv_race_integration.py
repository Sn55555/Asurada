"""Route complete race questions and independently evidenced radio reports to the TV cards."""

from functools import lru_cache

from .tv_driving_cards import driving_alert_words, driving_idle_reports, driving_query_matches, driving_query_words
from .tv_vehicle_cards import vehicle_alert_words, vehicle_idle_reports, vehicle_question, vehicle_query_words


@lru_cache(maxsize=256)
def _selectors(text):
    return tuple(select for matches, select in ((driving_query_matches, driving_query_words),
                                                (vehicle_question, vehicle_query_words)) if matches(text))


def reviewed_answer(state, text):
    if not text or len(text) > 300:
        return None
    for select in _selectors(text):
        if words := select(state, text):
            return words
    return None


def reviewed_alerts(state, action_code, fallback):
    if state is None or state.raw.get("session_paused"):
        return
    if action_code == "NONE":
        yield from vehicle_idle_reports(state)
        yield from driving_idle_reports(state)
        return
    for selector in (vehicle_alert_words, driving_alert_words):
        words = selector(state, action_code, fallback)
        if words:
            yield words


def alert_still_current(job, state, *, snapshot_age=0.0):
    meta = job.metadata
    for words in reviewed_alerts(state, meta["tv_race_trigger"], meta.get("tv_fallback_text", "")):
        if all(words.get(key) == meta.get(key) for key in
               ("tv_dialogue_id", "tv_dialogue_zh", "tv_dialogue_ja", "tv_alert_key")):
            return meta.get("tv_clip_seconds", 0) + snapshot_age <= words.get("tv_max_seconds", float("inf"))
    return False
