import unittest

from asurada.audio_io import AudioChunk, AudioFormat
from asurada.vad import EnergyVadBackend


class EnergyVadPcmTests(unittest.TestCase):
    def test_signed_pcm_and_rms_rounding(self):
        for width in (1, 2, 3, 4):
            with self.subTest(width=width):
                pcm = b"".join(value.to_bytes(width, "little", signed=True) for value in (-30, 40))
                chunk = AudioChunk(1, 0, pcm, AudioFormat(sample_width_bytes=width))
                result = EnergyVadBackend(rms_threshold=35).analyze(chunk)
                self.assertEqual(result.metadata["rms"], 35)
                self.assertEqual(result.speech_probability, 0.5)
                self.assertTrue(result.speech_detected)

    def test_s16le_threshold_and_empty_chunk(self):
        vad = EnergyVadBackend(rms_threshold=900)
        for pcm, expected_rms in ((b"", 0), (b"\x7c\xfc", 900), (b"\x7d\xfc", 899)):
            with self.subTest(expected_rms=expected_rms):
                result = vad.analyze(AudioChunk(1, 0, pcm))
                self.assertEqual(result.metadata["rms"], expected_rms)
                self.assertEqual(result.speech_detected, expected_rms >= 900)

    def test_rejects_partial_sample(self):
        with self.assertRaises(ValueError):
            EnergyVadBackend().analyze(AudioChunk(1, 0, b"\x01"))
