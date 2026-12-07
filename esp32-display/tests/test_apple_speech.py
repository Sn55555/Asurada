import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import head_voice
from cockpit_capture import CAPTURE_HINTS, SPEECH_ARGS


class AppleSpeechTests(unittest.TestCase):
    def test_launch_uses_cockpit_config_and_file_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            audio = Path(tmp) / "input.wav"
            audio.touch()

            def launch(args, **options):
                self.assertEqual(args[:5], ["/usr/bin/open", "-n", "-g", "-W", "-a"])
                self.assertEqual(tuple(args[args.index("--args") + 1:][:len(SPEECH_ARGS)]), SPEECH_ARGS)
                self.assertEqual(args[args.index("--audio-file") + 1], str(audio.resolve()))
                hints = Path(args[args.index("--hints-file") + 1])
                self.assertEqual(tuple(json.loads(hints.read_text())), CAPTURE_HINTS)
                dest = Path(args[args.index("--result-file") + 1])
                dest.write_text(json.dumps({"status": "recognized", "transcript_text": "你在吗"}))

            with patch.object(head_voice, "APPLE_APP", Path(tmp)), patch("head_voice.subprocess.run", side_effect=launch):
                self.assertEqual(head_voice.transcribe(audio)["transcript_text"], "你在吗")

    def test_name_confirmation_survives_between_processes(self):
        result = {"status": "recognized", "transcript_text": "明日祥是谁",
                  "candidates": [{"text": "明日祥是谁"}, {"text": "明日香是谁"}]}
        heard = head_voice.interpret(result, {})
        self.assertEqual(heard["resolution"], "confirm")
        self.assertEqual(heard["candidate_count"], 2)
        self.assertIn("明日香", heard["line"]["zh"])
        next_context = json.loads(json.dumps({"pending": heard["pending"]}))
        confirmed = head_voice.interpret({"status": "recognized", "transcript_text": "对"}, next_context)
        self.assertEqual(confirmed["resolution"], "confirmed")
        self.assertIsNone(confirmed["pending"])
        self.assertIn("青梅竹马", confirmed["line"]["zh"])

    def test_no_speech_and_permission_do_not_call_chat(self):
        result = {"status": "authorization_denied", "transcript_text": ""}
        self.assertIn("语音识别", head_voice.interpret(result, {})["error"])
        result["status"] = "no_speech"
        self.assertEqual(head_voice.interpret(result, {})["text"], "")

    def test_error_code_distinguishes_service_from_no_speech(self):
        result = {"status": "error", "transcript_text": "",
                  "metadata": {"error_domain": "kAFAssistantErrorDomain", "error_code": "1101"}}
        failure = head_voice.interpret(result, {})
        self.assertIn("1101", failure["error"])
        self.assertEqual(failure["error_domain"], "kAFAssistantErrorDomain")
        result["metadata"]["error_code"] = "1110"
        self.assertEqual(head_voice.interpret(result, {})["status"], "no_speech")
