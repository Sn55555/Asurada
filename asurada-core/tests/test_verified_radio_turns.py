from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from asurada.brake_point_assist import _radio_zone_name
from asurada.corner_gear_assist import CornerGearAssistController, entry_gear_actionable
from asurada.radio_turns import layout_matches_frame, verified_turns
from asurada.track_model import CornerApex, load_track_profile


def test_generated_sequence_never_creates_a_spoken_turn():
    controller = CornerGearAssistController.__new__(CornerGearAssistController)
    austria = load_track_profile("Austria")
    fabricated = replace(austria, corner_apexes=[CornerApex("Corner 26 Apex", 3220., 100., 8)])
    calls = {t.corner_name:(t.apex_distance_m,t.recommended_gear) for t in controller._build_targets(fabricated)}
    assert calls["T6"] == (2752.,4)
    assert "T8" not in calls and "T26" not in calls
    reverse = {t.corner_name:t.apex_distance_m for t in
               controller._build_targets(replace(fabricated, track="Austria Reverse"))}
    assert reverse["T8"] == 2916.8 and "T26" not in reverse
    assert controller._build_targets(replace(fabricated, lap_length_m=5000)) == []
    assert not layout_matches_frame(austria, {"track_length_m":5000})
    assert _radio_zone_name(austria, "T6 Braking", 3090.).startswith("Corner ")


def test_missing_evidence_or_duplicate_numbers_mutes_label():
    row = dict(number=1, apex_m=500., gear=4, entry_gear_by_m=370., approach_kph=220)
    layout = dict(length_m=4000., turns=[row])
    with patch("asurada.radio_turns._layouts", return_value={"test":layout}):
        reader = verified_turns.__wrapped__
        assert reader("Test",4000.) == ()
        layout["anchors"] = [dict(number=1,apex_m=500.)]
        assert reader("Test",4000.) == (row,)
        layout["turns"].append(dict(row))
        assert reader("Test",4000.) == ()


def test_numbered_call_requires_enough_time_and_valid_track_conditions():
    row = next(r for r in verified_turns("Montreal",4361.) if r["number"]==3)
    assert row["announce_turn"]
    target = dict(recommended_gear=row["gear"], **row)
    raw = dict(lap_distance_m=380.3, gear=2, throttle=.8, brake=0.,
               pit_status="TIME_TRIAL", marshal_zone_flag=0)
    state = SimpleNamespace(raw=raw,safety_car="NONE",weather="Clear",
                            player=SimpleNamespace(lap_distance_m=None,speed_kph=180.,pit_status=None))
    duration = 3.252
    assert entry_gear_actionable(state,target,duration)
    for change in [dict(gear=4),dict(marshal_zone_flag=3),dict(marshal_zone_flag=None),
                   dict(lap_distance_m=410.),dict(lap_distance_m=365.),dict(pit_lane_timer_active=True),
                   dict(track_status="RED")]:
        state.raw = {**raw, **change}
        assert not entry_gear_actionable(state,target,duration)
