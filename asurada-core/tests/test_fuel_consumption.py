import pytest

from asurada.decode import decode_snapshot
from asurada.fuel_consumption import FuelConsumption
from asurada.packet_snapshot import CaptureSnapshotAssembler
from asurada.pdu_decoder import F125PacketDecoder
from phase1_all_track_udp_replay_regression import COMPACT_FIXTURE, load_real_udp_frame


def feed(history, frame, travelled, fuel, *, clean=True):
    return history.observe(frame=frame, lap=1+int(travelled//5000), position=travelled % 5000,
                           distance=travelled, length=5000, kg=fuel, clean=clean)


def test_endurance_starts_at_first_observed_distance_and_resets_after_refuel():
    history = FuelConsumption()
    assert feed(history, 10, 83500, 20) == (None, None)
    assert feed(history, 11, 88500, 18) == (9, None)
    assert feed(history, 9, 80000, 25) == (None, None)
    assert feed(history, 12, 91000, 17)[0] == pytest.approx(8.5)
    assert feed(history, 13, 91001, 22) == (None, None)
    assert feed(history, 14, 96001, 20) == (10, None)
    assert feed(history, 15, 96002, None) == (None, None)
    assert feed(history, 16, 97000, 19) == (None, None)


def test_recent_burn_interpolates_three_complete_consecutive_laps_and_clears_on_pit():
    history = FuelConsumption()
    frame = 0
    for travelled in range(240, 20300, 40):
        frame += 1
        result = feed(history, frame, travelled, 82 - 1.6*travelled/5000)
        if travelled < 20000:
            assert result[1] is None
    assert result[1] == pytest.approx(1.6)
    assert feed(history, frame+1, 20400, 75.3, clean=False)[1] is None


def test_crossing_after_gap_or_rewind_does_not_mix_windows():
    history = FuelConsumption()
    frame = 0
    for travelled in (4970, 5010, 9970, 10010, 14970, 15010, 19700, 20100):
        frame += 1
        result = feed(history, frame, travelled, 80-travelled/3000)
    assert result[1] is None
    assert feed(history, frame+1, 300, 50) == (None, None)


@pytest.mark.parametrize('mfd,index_mismatch,expected', [
    (-1.25, False, -1.25), (0, False, 0), (.405, False, .405),
    (None, False, None), (float('nan'), False, None), (float('inf'), False, None),
    (.405, True, None),
])
def test_status_packet_keeps_signed_instrument_value_out_of_endurance(mfd, index_mismatch, expected):
    decoder = F125PacketDecoder()
    assembler = CaptureSnapshotAssembler()
    session, packets = load_real_udp_frame(COMPACT_FIXTURE)
    snapshot = None
    for packet in (session, *packets.values()):
        envelope = decoder.decode_raw(packet)
        if envelope.kind == 'CarStatus':
            header = envelope.payload['header']
            if index_mismatch:
                header['player_car_index'] = (header['player_car_index'] + 1) % 22
            status = envelope.payload['body']
            if mfd is None:
                status.pop('fuel_remaining_laps')
                status.pop('fuel_in_tank')
            else:
                status['fuel_remaining_laps'] = mfd
        current = assembler.push(envelope)
        if current is not None:
            snapshot = current
    assert snapshot
    state = decode_snapshot(snapshot)
    assert state.raw['raw_fuel_laps_remaining'] == expected
    assert state.raw['track_length_m'] > 1000
    assert state.raw['derived_fuel_laps_remaining'] is None
    assert state.player.fuel_laps_remaining is None
    if mfd is None or index_mismatch:
        assert state.raw['fuel_in_tank'] is None


def test_single_lap_recorder_csv_keeps_mfd_separate_from_absolute_endurance(tmp_path):
    import csv
    from asurada.csv_ingest import LapCsvSource
    from asurada.assessment import assess_fuel

    row = dict.fromkeys(('speed_kmh throttle brake steer g_force_lateral g_force_longitudinal '
                         'ers_store_energy lap_distance_m session_time_s drs tyres_age_laps '
                         'frame_identifier overall_frame_identifier lap_time_s sector gear rpm '
                         'ers_deploy_mode g_force_vertical yaw pitch roll world_position_x '
                         'world_position_y world_position_z current_lap_invalid').split(), '0')
    row.update(track_name='Shanghai', lap_number='3', fuel_in_tank='70.8', fuel_remaining_laps='-0.4')
    path = tmp_path/'lap.csv'
    with path.open('w', newline='') as file:
        writer = csv.DictWriter(file, fieldnames=row)
        writer.writeheader()
        writer.writerow(row)
        writer.writerow(dict(row, fuel_in_tank='0', fuel_remaining_laps='0'))
        writer.writerow(dict(row, fuel_in_tank='', fuel_remaining_laps='nan'))
        writer.writerow(dict(row, fuel_remaining_laps='0'))
    states = [decode_snapshot(record) for record in LapCsvSource(path)]
    assert [s.raw['raw_fuel_laps_remaining'] for s in states] == [-.4, None, None, 0]
    assert [s.raw['fuel_in_tank'] for s in states] == [70.8, None, None, 70.8]
    for state in states:
        assert state.player.fuel_laps_remaining is None and state.total_laps == 3
        assert not state.raw['fuel_race_distance_known']
        assert assess_fuel(state).verdict == 'unavailable'
