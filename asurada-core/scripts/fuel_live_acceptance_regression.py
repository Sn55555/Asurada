from unittest.mock import patch
from types import SimpleNamespace
from regression_support import emit_result, runtime_clock
from phase3_voice_regression import make_state, make_strategy_decision, FakeSpeechBackend
from asurada.assessment import assess_fuel
from asurada.models import StrategyMessage
from asurada.output import ConsoleVoiceOutput
from asurada.output_contracts import fuel_secondary_current


@runtime_clock(1_000_000)
def run():
    state = make_state()
    state.source_timestamp_ms = 1_000_000
    state.lap_number = 1
    state.total_laps = 3
    state.raw.update(fuel_in_tank=4.2, fuel_capacity=110, fuel_laps_remaining_source='derived_from_sample_consumption')
    checks = {'short_race_small_load_not_critical': assess_fuel(state).verdict == 'unavailable'}
    state.raw['fuel_in_tank'] = 0
    checks['empty_tank_still_critical'] = assess_fuel(state).verdict == 'critical'
    state.raw['fuel_in_tank'] = 4.2
    state.lap_number = 2
    state.player.fuel_laps_remaining = 3
    checks['reliable_sufficient_estimate'] = assess_fuel(state).verdict == 'stable'
    state.player.fuel_laps_remaining = 1
    checks['reliable_deficit_still_critical'] = assess_fuel(state).verdict == 'critical'
    backend = FakeSpeechBackend()
    output = ConsoleVoiceOutput(backend=backend)
    def emit(code='LOW_FUEL', detail='fuel', secondary=None, *, hud_only=False):
        d = make_strategy_decision(state=state, code=code, priority=95, title=code, detail=detail)
        if secondary is not None:
            d.messages.append(secondary)
        if hud_only:
            d.debug['arbiter_v2']['output']['final_voice_action'] = None
        return output.emit(d, state=state, render=False)['event']

    def finish():
        backend.complete_all()
        output.tick()

    def heard(code):
        return sum(h['job']['action_code'] == code for h in backend._handles)

    # A rejected start, or a subsequently failed playback, must not consume the episode.
    with patch.object(backend, 'start', side_effect=RuntimeError('audio unavailable')):
        checks['failed_start_visible'] = emit()['event_type'] == 'failed'
    emit()
    with patch.object(backend, 'completion_error', return_value='audio unavailable'):
        finish()
    emit()
    finish()
    checks['failed_playback_retried'] = heard('LOW_FUEL') == 2
    with patch('time.monotonic', return_value=10_000_000_000):
        emit(detail='changed decimal')
    checks['same_deficit_stays_silent_after_minute'] = heard('LOW_FUEL') == 2

    fresh = StrategyMessage('CAR_CONTACT', 77, '与其他赛车发生接触。', '')
    wear = StrategyMessage('TYRE_WEAR_ALERT', 72, '轮胎磨损', '左前')
    emit(secondary=wear, hud_only=True)
    checks['hud_only_does_not_promote'] = heard('TYRE_WEAR_ALERT') == 0
    emit(secondary=wear)
    checks['wear_uses_fuel_slot'] = heard('TYRE_WEAR_ALERT') == 1
    job = output._active_envelope.job
    checks['fallback_requires_same_current_candidate'] = (
        fuel_secondary_current(job, SimpleNamespace(actions=[StrategyMessage('LOW_FUEL',95,'fuel',''),wear]))
        and not fuel_secondary_current(job, SimpleNamespace(actions=[fresh])))
    finish()

    # Missing measurements and isolated safe samples must not reopen an episode.
    state.player.fuel_laps_remaining = 3
    for t in (120,121):
        state.raw['session_time_s'] = t
        emit('NONE')
    state.raw['fuel_laps_remaining_source'] = 'unknown'
    state.raw['session_time_s'] = 180
    emit('NONE')
    state.raw['fuel_laps_remaining_source'] = 'derived_from_sample_consumption'
    state.player.fuel_laps_remaining = 1
    emit()
    checks['unknown_does_not_rearm'] = heard('LOW_FUEL') == 2
    state.player.fuel_laps_remaining = 3
    for t in (200,203.1):
        state.raw['session_time_s'] = t
        emit('NONE')
    state.player.fuel_laps_remaining = 1
    emit()
    finish()
    checks['confirmed_recovery_rearms'] = heard('LOW_FUEL') == 3
    state.session_epoch += 1
    emit()
    finish()
    checks['new_scope_warns_again'] = heard('LOW_FUEL') == 4
    state.session_epoch += 1
    emit()
    interrupted = emit('LOCAL_YELLOW')
    finish()
    emit()
    finish()
    checks['preempted_warning_retries'] = (interrupted['action_code'] == 'LOCAL_YELLOW' and heard('LOW_FUEL') == 6)
    output.shutdown(timeout_s=0)
    return {'passed': all(checks.values()), 'checks': checks}


if __name__ == '__main__':
    emit_result(run())
