import unittest
from dataclasses import replace
from tempfile import TemporaryDirectory
from unittest.mock import patch

from asurada.corner_gear_assist import CornerGearAssistController
from asurada.speech_applicability import validate_assist_applicability
from asurada.models import SessionState, DriverState, TyreState
from types import SimpleNamespace


class ExitGearTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        environment = patch.dict("os.environ", {"ASURADA_CORNER_GEAR_ASSIST_STATE_PATH": directory.name+"/gear.json"})
        environment.start()
        self.addCleanup(environment.stop)
        self.controller = CornerGearAssistController()
        self.state = SessionState(session_uid="test", track="Shanghai", lap_number=3, total_laps=9,
                                  weather="Clear", safety_car="NONE", rivals=[], source_timestamp_ms=10000,
                                  player=DriverState(0, "Driver", 1, 3, None, None, None, None, None,
                                                     TyreState(None, None, None), 68, pit_status="TIME_TRIAL",
                                                     lap_distance_m=4798),
                                  raw={"gear": 2, "throttle": .4, "brake": 0., "marshal_zone_flag": 0})
        self.controller.enable(state=self.state)

    def cue(self, state, *, seconds=1.02, allow_exit=True):
        return self.controller.maybe_build_reminder(state=state, clip_duration=lambda _: seconds, allow_exit=allow_exit)

    def test_retry_then_once_per_session_lap(self):
        self.assertIsNone(self.cue(self.state, allow_exit=False))
        self.assertEqual(self.cue(self.state).action_code, "CORNER_EXIT_GEAR_T14")
        self.assertIsNone(self.cue(self.state))
        self.assertEqual(self.cue(replace(self.state, session_epoch=1)).target.phase, "exit")
        self.assertEqual(self.cue(replace(self.state, lap_number=4, session_epoch=1)).target.phase, "exit")

    def test_cold_clip_and_short_runway(self):
        for seconds in (None, 3., float("nan")):
            self.assertIsNone(self.cue(self.state, seconds=seconds))
        late = replace(self.state, player=replace(self.state.player, lap_distance_m=4845))
        self.assertIsNone(self.cue(late))

    def test_delivery_checks_current_controls_even_after_crossing_apex(self):
        cue = self.cue(self.state)
        job = SimpleNamespace(action_code=cue.action_code, source_kind="corner_gear_assist",
                              metadata={"target":cue.target.to_dict(), "clip_seconds":cue.clip_seconds})
        latest = replace(self.state, source_timestamp_ms=10500, player=replace(self.state.player, lap_distance_m=4807))
        validate_assist_applicability(job, self.state, latest, wall_clock=lambda:10.5)
        for raw in ({"gear":3}, {"brake":.4}, {"throttle":None}, {"marshal_zone_flag":3}, {"session_paused":True}):
            with self.subTest(raw=raw), self.assertRaisesRegex(ValueError, "exit_gear_window"):
                validate_assist_applicability(job, self.state, replace(latest, raw={**latest.raw, **raw}),
                                             wall_clock=lambda:10.5)
        for invalid in (replace(latest, safety_car="FULL"), replace(latest, player=replace(latest.player, pit_status="PITTING"))):
            with self.assertRaisesRegex(ValueError, "exit_gear_window"):
                validate_assist_applicability(job, self.state, invalid, wall_clock=lambda:10.5)
        with self.assertRaisesRegex(ValueError, "timing_window"):
            validate_assist_applicability(job, self.state, latest, wall_clock=lambda:11.)
