"""Talk to Asurada in the garage via stdin, using the installed local Ollama model."""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
import time
from pathlib import Path
from uuid import uuid4

from asurada.asr_fast import KeywordFastIntentASR
from asurada.audio_io import AudioFormat
from asurada.llm_explainer import LlmExplainer, OllamaLlmExplainerBackend
from asurada.output import ConsoleVoiceOutput, NullSpeechBackend
from asurada.voice_input import VoiceInputCoordinator
from asurada.voice_turn import VoiceTurn
from phase3_macos_voice_loop import build_standby_state_and_message


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default=os.getenv("ASURADA_OLLAMA_MODEL") or "qwen3:8b")
    args = parser.parse_args()
    os.environ["ASURADA_OLLAMA_MODEL"] = args.model
    with tempfile.TemporaryDirectory() as tmp:
        for setting in ("ASURADA_TRAINING_MEMORY_DB", "ASURADA_RELATIONSHIP_DB",
                        "ASURADA_PIT_EVIDENCE_DB", "ASURADA_ATTACK_MODE_STATE_PATH"):
            os.environ[setting] = str(Path(tmp) / setting)
        coordinator = VoiceInputCoordinator(
            fast_intent_asr=KeywordFastIntentASR(), enable_llm_sidecar=True, llm_timeout_ms=30000,
            llm_explainer=LlmExplainer(backend=OllamaLlmExplainerBackend()),
        )
        voice = ConsoleVoiceOutput(backend=NullSpeechBackend())
        state, _ = build_standby_state_and_message()
        if sys.stdin.isatty():
            print("隼人，车库电台已就绪。输入问题，按 Ctrl-D 结束。", flush=True)
        try:
            for line in sys.stdin:
                question = line.strip()
                if not question:
                    continue
                now = int(time.time() * 1000)
                turn = VoiceTurn(turn_id=uuid4().hex, started_at_ms=now, ended_at_ms=now,
                                 audio_format=AudioFormat(), pcm_s16le=b"", chunk_count=0,
                                 source="text", completion_reason="submitted",
                                 metadata={"transcript_text": question})
                result = coordinator.process_completed_turn(state=state, turn=turn, voice_output=voice,
                                                            render=False)
                event = ((result.output_debug or {}).get("output_lifecycle") or {}).get("event") or {}
                answer = event.get("speak_text")
                if not answer:
                    print(f"本轮没有答句（{result.reason}）。", flush=True)
                    continue
                print(answer, flush=True)
                # The text is now visible. A silent audio backend cannot give a playback receipt.
                if event.get("action_code") == "QUERY_COMPANION_CHAT" and result.bundle:
                    coordinator.conversation_context.observe_response(
                        request_id=result.bundle["input_event"]["request_id"],
                        query_kind=result.bundle["structured_query"]["query_kind"],
                        action_code=event["action_code"], speak_text=answer, timestamp_ms=now,
                        metadata={"delivery_status": "displayed"})
        finally:
            voice.shutdown()


if __name__ == "__main__":
    main()
