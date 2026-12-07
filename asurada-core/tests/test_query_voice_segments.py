from threading import Event
from unittest.mock import Mock

import pytest

from asurada.query_voice_player import QueryPlayback
from asurada.query_voice_segments import segments
from phase3_macos_voice_loop import _expired_voice_turn
from asurada.capabilities.session import _handle_open_fallback


@pytest.mark.parametrize("text", [
    "注意。 前车 汉密尔顿 领先 5.484 秒。 前车还没进直接进攻窗口。 当前没有 DRS。",
    "左前轮磨损最高，31.0%。四轮平均磨损 20.5%，这套 C4 已跑 8 圈。",
    "左前轮磨得最快，最近 3 圈每圈增加 4.0 个百分点。照这个节奏，再跑两圈预计到 39.0%。按四轮平均磨损，约 14 圈到保胎线，约 19 圈到进站磨损线。",
])
def test_full_response_keeps_all_facts_without_runtime_translation(text):
    parts = segments(text, "ja", {})
    assert "".join(c for _, _, _, c in parts).replace(" ", "") == text.replace(" ", "")
    assert all(not needs_translation for _, _, needs_translation, _ in parts)


def test_cancel_cannot_start_late_audio():
    renderer, player = Mock(), Mock()
    started, release, ended = Event(), Event(), Event()
    def render(*args):
        started.set()
        release.wait(3)
        ended.set()
        return "render.wav"
    renderer.render.side_effect = render
    playback = QueryPlayback(renderer, player, segments("当前有 DRS。", "ja", {}))
    assert started.wait(2)
    playback.stop()
    release.set()
    assert ended.wait(2)
    assert playback.poll() == 0
    player.play.assert_not_called()


def test_discard_only_recoverable_answer_and_keep_clarification_short():
    assert _expired_voice_turn(RuntimeError("ValueError: speech_answer_snapshot_expired"))
    assert not _expired_voice_turn(RuntimeError("ValueError: invalid_speech_parameters"))
    for heard, expected in [("全球差距", "你问前车还是后车？"), ("来为", "没听明白，请再说一次。")]:
        text, _ = _handle_open_fallback(state=None, query_kind="open_fallback", schema_metadata={"query_text":heard})
        assert text == expected
