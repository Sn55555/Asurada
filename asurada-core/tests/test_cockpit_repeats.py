import io
import json
from pathlib import Path
import queue
import sys
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import cockpit_qa


class RepeatTests(unittest.TestCase):
    def reply(self, text):
        packet = {"message": {"content": json.dumps({"ja": text, "zh": "字幕"}, ensure_ascii=False)}, "done": True}
        return io.BytesIO((json.dumps(packet) + "\n").encode())

    def run_reply(self, question, answers):
        messages = [{"role": "system", "content": "test"}, {"role": "assistant", "content": "前の答えだ。"},
                    {"role": "user", "content": question}]
        phrases = queue.Queue()
        with patch.object(cockpit_qa, "chat", side_effect=[self.reply(a) for a in answers]) as model:
            cockpit_qa.generate_reply(messages, phrases, lambda zh: None, threading.Event(), {})
        return list(phrases.queue), model.call_count

    def test_stale_answer_is_never_spoken_and_retry_is_bounded(self):
        self.assertEqual(self.run_reply("你是不是觉得你很幽默", ["前の答えだ。", "別の答えだ。"]),
                         (["別の答えだ。", None], 2))
        phrases, n = self.run_reply("换一个说", ["前の答えだ。"] * 2)
        self.assertEqual(n, 2)
        self.assertNotIn("前の答えだ。", phrases)
        self.assertEqual(self.run_reply("再说一遍", ["前の答えだ。"]), (["前の答えだ。", None], 1))
