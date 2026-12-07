from types import SimpleNamespace
import pytest

from asurada.assessment import assess_domain, assess_fuel, remaining_fuel_distance_laps
from asurada.capabilities.resources import fuel_query_words
from asurada.output import ConsoleVoiceOutput
from asurada.race_voice import RaceVoice
from asurada.race_voice_catalog import key
from asurada.voice_input import VoiceInputCoordinator
from asurada.wake_word import WakeWordGate
from phase3_voice_input_regression import _make_turn
from phase3_voice_regression import FakeSpeechBackend
from tv_replay_vehicle import _frame


def spain(**updates):
    state = _frame()
    state.lap_number, state.total_laps = 18, 66
    state.raw.update(raw_fuel_laps_remaining=.405, track_length_m=4664,
                     lap_distance_m=322.3, total_distance_m=17 * 4664 + 322.3,
                     fuel_in_tank=77.648, fuel_capacity=110, derived_fuel_laps_remaining=47.182,
                     recent_fuel_endurance_laps=47.56, fuel_laps_remaining_source="derived_from_sample_consumption")
    state.raw.update(updates)
    return state


@pytest.mark.parametrize(("mfd", "verdict"), [(.405, "stable"), (.001, "stable"), (0., "stable"),
                                              (-.001, "critical"), (-1.2, "critical")])
def test_signed_mfd_arbitrates_and_keeps_pace_estimate_separate(mfd, verdict):
    state = spain(raw_fuel_laps_remaining=mfd)
    fuel = assess_fuel(state)
    assert (fuel.source, fuel.quality, fuel.margin_laps, fuel.verdict) == ("game_mfd", "observed", mfd, verdict)
    assert assess_domain(state).labels.fuel_state == verdict
    assert fuel.pace_source == "recent_three_laps" and fuel.pace_margin_laps == pytest.approx(-1.3709, abs=.001)
    assert "0.0 圈" not in fuel.describe()


@pytest.mark.parametrize("invalid", [True, "0.4", None, float("nan"), float("inf")])
def test_invalid_or_unavailable_mfd_cannot_mask_source_or_invent_an_absolute_range(invalid):
    state = spain(raw_fuel_laps_remaining=invalid, fuel_laps_remaining_source="raw_protocol_fallback",
                  recent_fuel_endurance_laps=None)
    assert (assess_fuel(state).verdict, assess_fuel(state).margin_laps) == ("unavailable", None)
    state.raw["fuel_laps_remaining_source"] = "derived_from_sample_consumption"
    fuel = assess_fuel(state)
    assert (fuel.quality, fuel.source) == ("estimated", "derived_from_sample_consumption")
    assert fuel.pace_margin_laps == pytest.approx(47.182 - (49 - 322.3 / 4664))


@pytest.mark.parametrize("ineligible", [dict(timing_mode="qualifying_like"), dict(timing_mode="session_type_estimated"),
                                        dict(timing_mode="time_trial_disabled"), dict(timing_mode="unknown", session_type="Qualifying"),
                                        dict(session_paused=True),
                                        dict(result_status=4), dict(fuel_race_distance_known=False)])
def test_nonracing_frames_do_not_predict_a_race_finish_or_raise_an_alarm(ineligible):
    state = spain(raw_fuel_laps_remaining=-1.2, **ineligible)
    fuel = assess_fuel(state)
    assert fuel.verdict == "unavailable" and fuel.margin_laps is None
    assert fuel.fuel_kg == pytest.approx(77.648)


def test_archived_fallback_zero_was_also_written_for_a_missing_field():
    state = spain(raw_fuel_laps_remaining=0., derived_fuel_laps_remaining=None,
                  recent_fuel_endurance_laps=None, fuel_laps_remaining_source="raw_protocol_fallback")
    assert assess_fuel(state).verdict == "unavailable"
    state.raw["fuel_laps_remaining_source"] = "unavailable"
    assert assess_fuel(state).mfd_margin_laps == 0.


def test_finish_distance_on_old_archives_and_across_the_timing_line():
    before = spain(lap_distance_m=4662, total_distance_m=18 * 4664 - 2)
    before.raw.pop("track_length_m")
    after = spain(lap_distance_m=4, total_distance_m=18 * 4664 + 4)
    after.lap_number += 1
    assert remaining_fuel_distance_laps(before) - remaining_fuel_distance_laps(after) == pytest.approx(6/4664)
    after.raw["fuel_lap_distance_m"] = -60
    assert remaining_fuel_distance_laps(after) == 48
    state = spain(fuel_in_tank=0.)
    assert assess_fuel(state).source == "tank_ratio" and "油箱已空" in assess_fuel(state).describe()


def test_microphone_preserves_signed_bilingual_reading_even_with_a_cold_query_cache(tmp_path):
    state = spain()
    output = ConsoleVoiceOutput(backend=FakeSpeechBackend())
    try:
        coordinator = VoiceInputCoordinator(wake_word_gate=WakeWordGate(enabled=True), enable_llm_sidecar=False)
        for question, fragment in (("燃油够跑吗", "仪表显示，多 0.4 圈。照最近三圈的用油，预计差 1.4 圈。"),
                                   ("油箱里还有多少公斤", "油箱里还有 77.6 公斤。"),
                                   ("这些油还能跑几圈", "照最近三圈的用油，还能跑 47.6 圈。")):
            coordinator.process_completed_turn(state=state, turn=_make_turn("阿斯拉达，"+question+"？"),
                                               voice_output=output, render=False)
            job = SimpleNamespace(**output.backend._handles[-1]["job"])
            assert job.speak_text == fragment
            assert job.metadata["fuel_reading"] == {"zh": fragment, "ja": fuel_query_words(state, question, "ja")}
            for lang in ("ja", "zh"):
                voice = object.__new__(RaceVoice)
                voice.language, voice.root, voice.catalog = lang, tmp_path, {}
                reading = job.metadata["fuel_reading"][lang]
                assert voice.resolve(job) == ("generate", tmp_path / lang / (key(reading)+".wav"), reading)
            output.backend.complete_all()
            output.tick()
    finally:
        output.shutdown()
