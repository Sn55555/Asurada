from types import SimpleNamespace
import wave

from asurada.drs_open_radio import DrsOpenRadio, START
from asurada.race_voice import RaceVoice


def frame(radio, now, opened, *, mode=1, allowed=True, snapshot_time=None):
    radio.observe({
        "LapData": {"header": {"session_time_s": now}, "body": {"result_status": 2, "pit_status": 0}},
        "CarTelemetry": {"body": {"drs": opened}},
        "CarStatus": {"body": {"ers_deploy_mode": mode, "drs_allowed": allowed}}
    }, {"session_type": 16})
    return radio.take(now if snapshot_time is None else snapshot_time)


def test_only_open_edge_speaks_once_with_no_timer():
    radio = DrsOpenRadio()
    assert frame(radio, 0, False, mode=3) is None
    assert frame(radio, .1, True, mode=0) == {"at": .1, "code": START}
    for tick in range(2, 90):
        assert frame(radio, tick/10, True) is None
    assert frame(radio, 9, False) is None
    assert frame(radio, 10, True) is None  # gap: actual opening time unknown
    assert frame(radio, 10.1, False) is None
    assert frame(radio, 10.2, True)["code"] == START


def test_packaged_synthesized_line():
    voice = RaceVoice.__new__(RaceVoice)
    route, path, _, caption = voice._resolve_line(SimpleNamespace(action_code=START))
    assert route == "drs_synthesized" and caption == "推进器启动。"
    with wave.open(str(path)) as clip:
        assert clip.getframerate() == 24000 and clip.getnchannels() == 1


def test_older_completed_snapshot_does_not_consume_newer_opening():
    radio = DrsOpenRadio()
    assert frame(radio, 20., False) is None
    assert frame(radio, 20.10, True, snapshot_time=20.05) is None
    assert radio.take(20.10) == {"at": 20.10, "code": START}
    assert radio.take(20.11) is None
    assert frame(radio, 20.20, False) is None
    assert frame(radio, 20.30, True, snapshot_time=20.25) is None
    assert radio.take(20.50) is None
