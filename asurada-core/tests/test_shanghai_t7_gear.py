import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from asurada.corner_gear_assist import CornerGearAssistController
from asurada.speech_applicability import validate_assist_applicability


class ShanghaiT7Tests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        env = patch.dict(os.environ, {"ASURADA_CORNER_GEAR_ASSIST_STATE_PATH": str(Path(directory.name)/"gear.json")})
        env.start()
        self.addCleanup(env.stop)
        self.controller = CornerGearAssistController()
        self.state = SimpleNamespace(
            session_uid="Shanghai", session_epoch=0, lap_number=1, track="Shanghai", source_timestamp_ms=10_000,
            player=SimpleNamespace(lap_distance_m=1681., speed_kph=155., pit_status="TIME_TRIAL"),
            safety_car="NONE", raw={"gear": 3, "marshal_zone_flag": 0, "throttle": 1., "brake": 0.},
        )
        self.controller.enable(state=self.state)

    def test_clip_deadline_and_retry(self):
        self.state.track = "Austria"
        self.state.player.lap_distance_m = 2434.36
        self.state.player.speed_kph = 232.
        self.state.raw["gear"] = 6
        cue = self.controller.maybe_build_reminder
        self.assertIsNone(cue(state=self.state, clip_duration=lambda _: None))
        self.assertIsNone(cue(state=self.state, clip_duration=lambda _: 2.9))
        self.assertIsNone(cue(state=self.state, clip_duration=lambda _: 1.494, allow_timed_entry=False))
        reminder = cue(state=self.state, clip_duration=lambda _: 1.494)
        self.assertEqual((reminder.action_code, reminder.target.apex_distance_m, reminder.target.recommended_gear),
                         ("CORNER_GEAR_T6", 2752., 4))
        self.assertIsNone(cue(state=self.state, clip_duration=lambda _: 1.494))
        job = SimpleNamespace(action_code=reminder.action_code, source_kind="corner_gear_assist",
                              metadata={"target":reminder.target.to_dict(), "clip_seconds":1.494})
        validate_assist_applicability(job, self.state, self.state, wall_clock=lambda:10.)
        with self.assertRaisesRegex(ValueError, "entry_gear_window"):
            validate_assist_applicability(job, self.state, self.state, wall_clock=lambda:10.7)

    def test_no_delayed_call_in_t8_or_after_early_shift(self):
        for distance, gear, brake in [(1681.,3,0.), (1681.,6,0.), (1681.,3,.5), (1800.,5,0.), (2339.,4,0.)]:
            with self.subTest(distance=distance, gear=gear, brake=brake):
                self.state.player.lap_distance_m = distance
                self.state.raw.update(gear=gear, brake=brake)
                cue = self.controller.maybe_build_reminder(state=self.state, clip_duration=lambda _: 1.494)
                self.assertTrue(cue is None or cue.action_code != "CORNER_GEAR_T7")
