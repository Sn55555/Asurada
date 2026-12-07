"""Headset PCM and telemetry share ownership even while a physical stop is pending."""
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import time
from types import SimpleNamespace

from asurada.cockpit_audio import headset_stream
from asurada.output import ConsoleVoiceOutput
from asurada.radio_recall import RadioRecall
from asurada.speech_client import SharedSpeechClient
from asurada.speech_service import SpeechService, read_message
from phase3_attack_mode_regression import _state
from phase3_voice_regression import FakeSpeechBackend
from test_race_radio_episodes import decision


def test_service_owns_stream_and_damage_preempts(monkeypatch, tmp_path):
    mock_player = tmp_path / "silent"
    mock_player.write_text("#!" + sys.executable + '\nimport os\n'
        'os.read(0,4)\nprint("ready", flush=True)\nos.read(0,4)\n')
    mock_player.chmod(0o700)
    monkeypatch.setattr("asurada.cockpit_audio.HELPER", mock_player)
    output = ConsoleVoiceOutput(backend=FakeSpeechBackend())
    state = _state(gap_ahead=2, drs_available=False)
    state.raw.update(wing_damage_pct={"front_right":86}, session_time_s=1)
    output.bind_session(state)
    directory = TemporaryDirectory(dir="/tmp")
    service = SpeechService(Path(directory.name) / "radio.sock", output=output).start()
    try:
        client = SharedSpeechClient(service.path)
        ctx = client.call("radio_context")
        with headset_stream(client, 1, 24000, ctx) as (stream, control):
            stream.sendall(b"abcd")
            assert stream.recv(6) == b"ready\n"
            assert client.playback_status()["status"] == "playing"
            assert output.open_cockpit_turn("second", None, ctx["owner"], ctx["scope"]) == "busy"
            pending = decision("TYRE_WEAR_ALERT", "左前轮磨损35%。")
            output.emit(pending, state=state, render=False)
            assert not output.backend._handles
            output.emit(decision("FRONT_WING_DAMAGE", "右前翼受损，可能影响转向。"), state=state, render=False)
            result = read_message(control)
            assert result["outcome"] == "interrupted"
            deadline = time.monotonic() + 1
            while not output.backend._handles and time.monotonic() < deadline:
                time.sleep(.005)
            assert output.backend._handles[0]["job"]["action_code"] == "FRONT_WING_DAMAGE"
            assert stream.recv(1) == b""
        assert not client.call("radio_context")["recent"]  # Fake backend has no localized playback evidence.
        output.backend.complete_all()
    finally:
        service.close()
        directory.cleanup()


def test_history_keeps_verified_partial_and_never_confuses_request_with_clip():
    history = RadioRecall()
    state = SimpleNamespace(lap_number=2, raw={"session_time_s":96.385})
    job = SimpleNamespace(output_event_id="radio-1", action_code="DEFEND_WINDOW", source_kind="strategy_broadcast",
        speak_text="主直道尽头防角田。", metadata={"race_voice_language":"ja","race_voice_spoken":"後続車が接近中。",
        "defence_window":{"name":"角田","gap_s":.283}})
    handle = SimpleNamespace(timing={})
    history.begin(job,state)
    history.observe(handle,"failed")
    assert history.recent() == []
    history.begin(job,state)
    handle.timing["presentation_wall_ms"] = time.time()*1000-1
    history.observe(handle)
    assert history.recent()[0]["status"] == "playing"
    history.observe(handle,"interrupted")
    assert len(history.recent()) == 1
    assert history.recent()[0]["clip"] == "後続車が接近中。"
    assert history.recent()[0]["status"] == "interrupted"


def test_quoted_defence_uses_correct_receipt_after_another_alert():
    from asurada.radio_recall import recall_readings
    from cockpit_qa import asks_about_radio

    prior = dict(code="DEFEND_WINDOW", clip="後続車が接近中。", caption="后车逼近。",
                 status="complete", defence={"name":"角田","place":"主直道尽头","gap_s":.283})
    last = dict(code="CAR_CONTACT",clip="他車と接触した。",caption="与其他赛车发生接触。",
                status="complete",defence={})
    records = [prior,last]
    why = "刚才为什么让我防守？"
    assert asks_about_radio(why, [])
    assert not asks_about_radio("你刚才说了什么？", [])
    ja, zh = next(iter(recall_readings(why, records).items()))
    assert "後続車が接近中" in ja and "ツノダ" in ja and "0.28秒" in ja
    assert "主直道尽头" in zh
    assert "他車と接触した" in next(iter(recall_readings("刚才实际播了什么？", records)))
    assert "ツノダ" not in next(iter(recall_readings("刚才为什么让我防拉塞尔？", records)))
    assert "後続車が接近中" not in next(iter(recall_readings(why,[{**prior,"status":"interrupted"}])))
