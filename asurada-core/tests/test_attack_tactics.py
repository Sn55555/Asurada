from dataclasses import replace
from types import SimpleNamespace as NS

import pytest
from asurada.attack_forecast import approaches
from asurada.attack_opportunity import AttackOpportunities, validate_attack_cue
from asurada.attack_tactics import AttackTactics, Sample, attack_instruction, select_method, sustained_exit_gain


def test_gate_coverage_is_independent_of_defence():
    assert {z.entry for z in approaches("Miami", all_braking=True)} == {265, 1545, 3000, 3405, 4765}
    assert {z.entry for z in approaches("Miami")} == {265, 3000, 4765}


@pytest.mark.parametrize(
    "zone,brake,side1,side2,exit_drive,tow,expected",
    [
        ("deployment_straight", 0, 1, 1, False, True, "drs_tow"),
        ("high_load_management", 0, None, None, False, False, "pressure_build"),
        ("braking_entry", 0.6, -3, -3, False, False, "inside_outbrake"),
        ("braking_entry", 0.6, None, None, False, False, "late_braking_lunge"),
        ("apex_rotation", 0.05, 3, 3, False, False, "outside_carry"),
        ("exit_traction", 0, 3, -3, True, False, "switchback"),
        ("deployment_straight", 0, 0, 1, True, True, "traction_pass"),
    ],
)
def test_choices_require_motion_and_line_evidence(zone, brake, side1, side2, exit_drive, tow, expected):
    sample = Sample(0, 18, side1, (1, 0), zone, 0.9, brake)
    pair = [sample, replace(sample, time=1.0, lead=12, lateral=side2, heading=(0.97, 0.24))]
    args = {"forecast_ok": False, "tow": tow, "braking_ahead": False, "exit_drive": exit_drive}
    assert select_method(pair, zone, 6, 18, **args)[0] == expected
    assert select_method(pair, zone, -2, -8, **args)[0] is None


def race():
    p = NS(
        car_index=9,
        lap=2,
        position=3,
        speed_kph=180,
        gap_confidence_ahead="high",
        gap_ahead_s=0.3,
        lap_distance_m=1260,
        world_position_x=20,
        world_position_z=20,
    )
    c = NS(
        car_index=5,
        name="A",
        lap=2,
        position=2,
        speed_kph=168,
        status_tags=[],
        pit_status="NONE",
        lap_distance_m=1280,
        world_position_x=40,
        world_position_z=21,
    )
    return NS(
        player=p,
        rivals=[c],
        track="Miami",
        session_uid="race",
        session_epoch=0,
        lap_number=2,
        safety_car="NONE",
        raw={
            "result_status": 2,
            "pit_status_code": 0,
            "marshal_zone_flag": 1,
            "world_forward_dir": {"x": 1, "z": 0},
            "throttle": 0.9,
            "brake": 0.03,
            "steer": 0.05,
            "ers_store_energy": 1000,
            "drs_open": False,
            "forecast_drs_allowed": False,
        },
    )


def advance(s, policy, i, gaining=True):
    s.raw["session_time_s"] = i * 0.1
    s.player.lap_distance_m = 1260 + 5 * i
    lead = 23 + (-0.42 if gaining else 0.42) * i
    s.player.world_position_x = 20 + 5 * i
    r = s.rivals[0]
    r.lap_distance_m = s.player.lap_distance_m + lead
    r.world_position_x = s.player.world_position_x + lead
    return policy.observe(s, True, None)


def test_non_deployment_battle_works_at_low_energy_and_resets_on_target_flag_or_rewind():
    s = race()
    policy = AttackTactics()
    for i in range(12):
        selected = advance(s, policy, i)
    assert selected["method"] == "pressure_build" and selected["target"] == 5
    s.rivals[0].car_index = 8
    assert advance(s, policy, 12)["method"] is None
    s.raw["marshal_zone_flag"] = 3
    assert advance(s, policy, 13)["reason"] == "race_or_telemetry_unavailable"
    s.raw["marshal_zone_flag"] = 1
    s.session_epoch += 1
    assert advance(s, policy, 1)["method"] is None
    s.rivals[0].speed_kph = 195
    for i in range(2, 16):
        negative = advance(s, policy, i, False)
    assert negative["method"] is None


def test_tactical_speech_rechecks_method_target_and_remaining_time():
    s = race()
    policy = AttackTactics()
    for i in range(12):
        pick = advance(s, policy, i)
    now = pick["clock_s"]
    s.assessment = NS(labels=NS(race_state="green", dynamics_state="stable", defend_state="clear"))
    s.decision_record = NS(arbitration={"attack_selection": pick}, actions=[])
    m = {
        "phase": "forecast",
        "duel_id": pick["id"],
        "method": pick["method"],
        "observed_s": now,
        "latest_useful_s": now + 3,
        "key_seconds": 2,
        "speech_deadline": now + 8,
        "front_car_index": 5,
    }
    assert validate_attack_cue(m, s, "ATTACK_WINDOW")
    assert not validate_attack_cue(m, s, "ATTACK_WINDOW", delivery_delay_s=5)
    assert not validate_attack_cue(dict(m, front_car_index=7), s, "ATTACK_WINDOW")
    assert not validate_attack_cue(dict(m, method="switchback"), s, "ATTACK_WINDOW")
    assert not validate_attack_cue(m, s, "TYRE_WEAR_ALERT")
    assert validate_attack_cue(dict(m, heard_alerts=["TYRE_WEAR_ALERT"]), s, "TYRE_WEAR_ALERT")
    s.raw["marshal_zone_flag"] = 3
    assert not validate_attack_cue(m, s, "ATTACK_WINDOW")


def test_a_faster_escape_on_another_line_does_not_hide_the_catchable_car():
    from asurada.attack_tactics import target_on_run

    first = NS(speed_kph=230)
    next_car = NS(speed_kph=195)
    nearby = [(8, first, (8, -2.6)), (15, next_car, (15, 1.0))]
    assert target_on_run(nearby, 210)[1] is next_car
    blocked = [(8, first, (8, 1.1)), nearby[1]]
    assert target_on_run(blocked, 210)[1] is first


def test_only_the_still_valid_spoken_instruction_survives_a_brake_release():
    state = race()
    state.raw.update(session_time_s=10., brake=.02, steer=0.)
    state.assessment = NS(labels=NS(race_state="green", dynamics_state="stable", defend_state="clear"))
    plan = attack_instruction(state, "late_braking_lunge", "gaining_under_braking", 15.)
    hold = plan["compact_text"].rstrip("。")
    original = plan["text"].rstrip("。")
    plan.update(text=plan["compact_text"], condition="holding_line_under_braking")
    pick = dict(id="duel", target=5, clock_s=10., runway_s=5., method="late_braking_lunge",
                reason="gaining_under_braking", instruction=plan)
    state.decision_record = NS(arbitration={"attack_selection": pick}, actions=[])
    meta = dict(phase="forecast", duel_id="duel", front_car_index=5, observed_s=9., latest_useful_s=12.,
                method=pick["method"], plan_action=plan["action"], condition="gaining_under_braking",
                key_seconds=1., speech_deadline=15.)
    assert not validate_attack_cue(dict(meta, key_phrase=original), state, "ATTACK_WINDOW", starting=False)
    assert validate_attack_cue(dict(meta, key_phrase=hold), state, "ATTACK_WINDOW", starting=False)
    assert not validate_attack_cue(dict(meta, key_phrase=original), state, "ATTACK_WINDOW")


def test_audible_tow_uses_its_own_deadline_when_the_braking_preview_expires():
    state = race()
    now = 172.281
    state.raw.update(session_time_s=now, brake=0., steer=0.)
    state.assessment = NS(labels=NS(race_state="green", dynamics_state="stable", defend_state="clear"))
    pick = dict(id="duel", target=5, clock_s=now, method="pressure_build", reason="reachable_braking_point",
                lead_m=46.96, lateral_m=-.55, closing_mps=.96, runway_s=11.32, traffic_close=False,
                instruction=attack_instruction(state, "pressure_build", "reachable_braking_point", now))
    state.decision_record = NS(arbitration={"attack_selection": pick}, actions=[])
    meta = dict(phase="forecast", duel_id="duel", front_car_index=5, method="drs_tow", plan_action="drs_tow",
                observed_s=now-.8, latest_useful_s=now+2., key_seconds=.96, speech_deadline=now+10.)
    assert validate_attack_cue(meta, state, "ATTACK_WINDOW", starting=False)
    assert not validate_attack_cue(meta, state, "ATTACK_WINDOW")
    for change in (dict(target=6), dict(lateral_m=2.6), dict(lead_m=3.), dict(closing_mps=-.2),
                   dict(closing_mps=None), dict(traffic_close=True), dict(runway_s=0.)):
        state.decision_record.arbitration["attack_selection"] = {**pick, **change}
        assert not validate_attack_cue(meta, state, "ATTACK_WINDOW", starting=False)
    state.decision_record.arbitration["attack_selection"] = dict(
        pick, method="inside_outbrake", reason="inside_run_toward_known_corner",
        instruction=attack_instruction(state, "inside_outbrake", "inside_run_toward_known_corner", now+6))
    assert not validate_attack_cue(meta, state, "ATTACK_WINDOW", starting=False)
    state.decision_record.arbitration["attack_selection"] = pick
    assert not validate_attack_cue(dict(meta, speech_deadline=now), state, "ATTACK_WINDOW", starting=False)
    assert not validate_attack_cue(dict(meta, plan_action="open_drs", drs_location="主直道"), state,
                                   "ATTACK_WINDOW", starting=False)
    assert not validate_attack_cue(meta, state, "DEFEND_WINDOW", starting=False)
    assert not validate_attack_cue(meta, state, "LOW_FUEL", starting=False)
    state.raw["brake"] = .14
    assert not validate_attack_cue(meta, state, "ATTACK_WINDOW", starting=False)
    state.raw.update(brake=0., marshal_zone_flag=3)
    assert not validate_attack_cue(meta, state, "ATTACK_WINDOW", starting=False)


def test_braking_advice_takes_over_from_tow_with_a_measured_speed_advantage():
    sample = Sample(0, 27, 1, (1, 0), "deployment_straight", 1.0, 0)
    pair = [sample, replace(sample, time=1.0, lead=21)]
    assert select_method(pair, "deployment_straight", 6, 19, True, True, True)[0] == "late_braking_lunge"
    assert select_method(pair, "deployment_straight", 0, 0, True, True, True) == (
        "pressure_build",
        "reachable_braking_point",
    )


@pytest.mark.parametrize("room,expected", [(7, "full"), (4, "compact"), (2.9, None)])
def test_both_lengths_obey_the_same_condition_and_model_deadline(room, expected):
    state = race()
    state.raw["steer"] = 0.
    state.assessment = NS(labels=NS(race_state="green", dynamics_state="stable", defend_state="clear"))
    policy = AttackOpportunities()
    for now in (10., 10.5):
        state.raw["session_time_s"] = now
        plan = attack_instruction(state, "late_braking_lunge", "closing_toward_braking", now + room)
        pick = dict(instruction=plan, method="late_braking_lunge", reason="closing_toward_braking",
                    clock_s=now, target=5, lead_m=22., id="duel", text=plan["text"], runway_s=room)
        state.decision_record = NS(arbitration={"attack_selection": pick}, actions=[])
        decision = NS(debug={"attack_selection": pick}, messages=[])
        durations = {plan["text"]: 5., plan["compact_text"]: 2.}
        cue = policy._tactical_cue(state, decision, {}, (), durations.get)
    if expected is None:
        status = decision.debug["attack_radio"]
        assert cue is None and status["reason"] == "too_late_for_action"
        assert status["variant_seconds"] == {**durations, "留意入弯空位。": None}
        assert status["time_to_deadline_s"] == room and status["driver_margin_s"] == 1.
        policy._tactical_cue(state, decision, {}, (), lambda _: None)
        status = decision.debug["attack_radio"]
        assert status["reason"] == "tactical_audio_unavailable"
        assert all(seconds is None for seconds in status["variant_seconds"].values())
    else:
        assert cue.text == plan["text" if expected == "full" else "compact_text"]
        assert cue.metadata["key_seconds"] == durations[cue.text]
        assert cue.metadata["condition"] == "closing_on_approach"
        assert cue.metadata["speech_deadline"] == plan["speak_by_s"]
        assert cue.metadata["stage_id"] == "duel:prepare"
        state.raw["steer"] = .09
        assert not validate_attack_cue(cue.metadata, state, "NONE")
        state.raw["steer"] = 0.
        # A yellow flag invalidates the advice even when the clip still fits.
        state.raw["marshal_zone_flag"] = 3
        assert not validate_attack_cue(cue.metadata, state, "NONE")
        assert not validate_attack_cue(cue.metadata, state, "NONE", starting=False)


def test_prepositioned_driver_can_get_a_lane_choice_before_the_brakes():
    first = Sample(0, 23, -3, (1, 0), "deployment_straight", 1.0, 0.0)
    pair = [first, replace(first, time=1.0, lead=18)]
    assert (
        select_method(pair, "deployment_straight", 5, 14, True, False, True, known_turn=42)[0]
        == "inside_outbrake"
    )
    assert select_method(pair, "deployment_straight", 5, 14, True, False, True)[0] == "late_braking_lunge"


@pytest.mark.parametrize("reference,samples,expected", [
    (700., [0., .10, .20, .30], True),
    (None, [0., .10, .20, .30], False),
    (700., [0., .15, .30, .30], False),
])
def test_last_timely_entry_preview_needs_measured_braking_and_stable_samples(reference, samples, expected):
    state = race()
    state.raw["steer"] = 0.
    state.assessment = NS(labels=NS(race_state="green", dynamics_state="stable", defend_state="clear"))
    policy = AttackOpportunities()
    for now in samples:
        state.raw["session_time_s"] = now
        plan = attack_instruction(state, "late_braking_lunge", "closing_toward_braking", 2.61)
        plan["brake_reference_m"] = reference
        pick = dict(id="duel", target=5, lead_m=45., method="late_braking_lunge", reason="closing_toward_braking",
                    clock_s=now, runway_s=3., instruction=plan, text=plan["text"])
        state.decision_record = NS(arbitration={"attack_selection": pick}, actions=[])
        decision = NS(debug={"attack_selection": pick}, messages=[])
        durations = {plan["text"]: 2.4, plan["compact_text"]: 1.28}
        cue = policy._tactical_cue(state, decision, {}, (), durations.get)
    assert (cue is not None) == expected
    if cue:
        assert cue.text == plan["compact_text"]
        assert cue.metadata["speech_deadline"] - now - cue.metadata["key_seconds"] >= 1.


@pytest.mark.parametrize("stage,action,withdraw", [
    ("prepare", "drs_tow", False), ("prepare", "look_for_entry_space", False),
    ("prepare", "open_drs", True), ("commit", "inside_outbrake", True),
])
def test_only_an_action_the_driver_was_told_to_take_can_be_withdrawn(stage, action, withdraw):
    from asurada.attack_opportunity import Opportunity, WindowSample

    state = race()
    state.raw["session_time_s"] = 12.
    state.assessment = NS(labels=NS(race_state="green", dynamics_state="stable", defend_state="clear"))
    policy = AttackOpportunities()
    sample = WindowSample(5, 3, 2, "Main Straight", 10., .4, 200., 400., 15.)
    window = policy.current = Opportunity("duel", sample, "actionable")
    policy.on_completed(NS(metadata={"attack_opportunity": dict(
        phase="forecast", id="phrase", duel_id="duel", stage=stage, plan_action=action)}))
    policy._close(state, "window_closed", 12.)
    assert window.delivered
    assert (policy._withdrawal(state, "NONE", 12.) is not None) == withdraw


def test_close_car_retains_location_and_a_new_prepare_tactic_can_speak():
    state = race()
    state.track = "Monaco"
    state.raw["steer"] = 0.
    state.assessment = NS(labels=NS(race_state="green", dynamics_state="stable", defend_state="clear"))
    policy = AttackOpportunities()
    gate = dict(corner="Corner 07 Braking")
    assert attack_instruction(state, "pressure_build", "reachable_braking_point", 20, forecast=gate)["text"] == "先跟车。隧道出口，内线空了再攻。"

    def observe(method, reason, now):
        state.raw["session_time_s"] = now
        plan = attack_instruction(state, method, reason, now + 6)
        pick = dict(id="same-duel", target=5, method=method, reason=reason, text=plan["text"],
                    clock_s=now, lead_m=10., instruction=plan, runway_s=6.)
        state.decision_record = NS(arbitration={"attack_selection": pick}, actions=[])
        decision = NS(debug={"attack_selection": pick}, messages=[])
        return policy._tactical_cue(state, decision, {}, (), lambda _: 1.)

    assert observe("late_braking_lunge", "closing_toward_braking", 10.) is None
    first = observe("late_braking_lunge", "closing_toward_braking", 10.5)
    assert first.text == "准备抢入弯，留出空位再进。"
    policy.on_started(NS(metadata={"attack_opportunity":first.metadata}))
    assert observe("late_braking_lunge", "closing_toward_braking", 10.6) is None
    assert observe("drs_tow", "aligned_in_tow", 10.8) is None
    second = observe("drs_tow", "aligned_in_tow", 11.3)
    assert second.text == "跟住尾流。" and second.metadata["stage_id"] == first.metadata["stage_id"]


@pytest.mark.parametrize("method,reason,expected", [
    ("pressure_build", "reachable_braking_point", "先跟车，刹车区有空位再攻。"),
    ("drs_tow", "aligned_in_tow", "跟住尾流。"),
    ("late_braking_lunge", "closing_toward_braking", "准备抢入弯，留出空位再进。"),
    ("traction_pass", "closing_under_exit_power", "出弯加速，追上前车。"),
    ("inside_outbrake", "inside_and_gaining_under_braking", "沿内线入弯，给外车留位。"),
    ("outside_carry", "outside_speed_advantage", "沿外线过弯，出弯争取并排。"),
    ("switchback", "crossed_from_outside_on_exit", "交叉线已切好，沿内线加速出弯。"),
])
def test_available_window_keeps_the_selected_tactic_and_target(method, reason, expected):
    state = race()
    state.assessment = NS(labels=NS(race_state="green", dynamics_state="stable", defend_state="clear"))
    policy = AttackOpportunities()
    for now in (10., 10.5):
        state.raw.update(session_time_s=now, steer=0.)
        plan = attack_instruction(state, method, reason, now + 8.)
        pick = dict(id="duel", target=5, method=method, reason=reason, clock_s=now, segment="Main Straight",
                    lead_m=12., instruction=plan, text=plan["text"], runway_s=8.)
        state.decision_record = NS(arbitration={"attack_selection": pick}, actions=[])
        decision = NS(debug={"attack_selection": pick}, messages=[])
        policy._selected_window(state, decision, pick)
        cue = policy._tactical_cue(state, decision, {}, (), lambda _: 1.)
    assert cue.text == expected
    assert (cue.metadata["method"], cue.metadata["front_car_index"]) == (method, 5)
    assert validate_attack_cue(cue.metadata, state, "NONE")
    job = NS(metadata={"attack_opportunity": cue.metadata})
    policy.on_started(job)
    policy.on_completed(job)
    policy._close(state, "window_closed", now)
    assert (policy._withdrawal(state, "NONE", now) is not None) == (plan["phase"] == "commit")


def test_unknown_rear_allows_verified_follow_line_and_still_checks_live_vehicle_and_flags():
    state = race()
    state.raw.update(session_time_s=10., steer=0.)
    state.assessment = NS(labels=NS(race_state="green", dynamics_state="stable", defend_state="unavailable"))
    pick = dict(id="duel", target=5, clock_s=10., runway_s=5., method="drs_tow", reason="aligned_in_tow",
                lead_m=18., lateral_m=-.5, closing_mps=2., instruction={"action":"drs_tow"})
    state.decision_record = NS(arbitration={"attack_selection":pick}, actions=[])
    meta = dict(duel_id="duel", phase="forecast", observed_s=10., latest_useful_s=13.,
                speech_deadline=15., front_car_index=5, method="drs_tow", key_seconds=1.,
                key_phrase="留在尾流里", plan_action="drs_tow", hold_line_only=True)
    assert validate_attack_cue(meta, state, "NONE")
    assert not validate_attack_cue(dict(meta, key_phrase="跟住尾流"), state, "NONE")
    assert not validate_attack_cue(dict(meta, hold_line_only=False), state, "NONE")
    assert not validate_attack_cue(dict(meta, front_car_index=7), state, "NONE")
    state.raw["marshal_zone_flag"] = 3
    assert not validate_attack_cue(meta, state, "NONE")
    state.raw["marshal_zone_flag"] = 1
    pick.update(method="traction_pass", reason="closing_under_exit_power", instruction={"action":"traction_pass"})
    assert not validate_attack_cue(meta, state, "NONE")
    assert validate_attack_cue(meta, state, "NONE", starting=False)
    pick["closing_mps"] = None
    assert not validate_attack_cue(meta, state, "NONE", starting=False)
    pick["closing_mps"] = 2.
    pick["lateral_m"] = 3.
    assert not validate_attack_cue(meta, state, "NONE", starting=False)
    pick["lateral_m"] = 0.
    state.assessment.labels.defend_state = "urgent"
    assert not validate_attack_cue(meta, state, "NONE", starting=False)


def test_still_behind_at_brake_onset_can_gain_inside_or_on_exit():
    first = Sample(21., 18., -3., (1., 0.), "braking_entry", .1, .4)
    braking = replace(first, time=22., lead=12., brake=.7, heading=(.97, .24))
    method, reason = select_method([first, braking], "braking_entry", 6., 19., False, False, True)
    assert (method, reason) == ("inside_outbrake", "inside_and_gaining_under_braking")
    later = replace(braking, lateral=None)
    method, reason = select_method([first, later], "braking_entry", 6., 19., False, False, True)
    assert (method, reason) == ("late_braking_lunge", "gaining_under_braking")
    # A missed radio deadline does not revoke the tactical observation.
    plan = attack_instruction(race(), method, reason, braking.time)
    assert plan["condition"] == "gaining_under_braking" and plan["phase"] == "commit"
    exit_sample = replace(later, time=23., lead=8., zone="exit_traction", throttle=.93, brake=0.)
    assert select_method([later, exit_sample], "exit_traction", 4., 12., False, False, False) == (
        "traction_pass", "closing_under_exit_power")


def test_sustained_power_credits_the_corner_before_the_map_switches_to_straight():
    sample = Sample(10., 24., 0., (1., 0.), "apex_rotation", .95, 0., False)
    run = [sample, replace(sample, time=10.35, lead=23.1), replace(sample, time=10.7, lead=21.3)]
    assert sustained_exit_gain(run)
    assert select_method(run, "apex_rotation", 3., 12., False, False, False,
                         exit_drive=True, opening_onto_straight=True)[0] == "traction_pass"
    assert select_method(run, "apex_rotation", 3., 12., False, False, False,
                         exit_drive=True)[0] != "traction_pass"
    for change in (dict(brake=.3), dict(wing_open=True), dict(throttle=None), dict(throttle=.1),
                   dict(zone="braking_entry"), dict(time=10.01)):
        assert not sustained_exit_gain([run[0], replace(run[1], **change), run[2]])
    assert not sustained_exit_gain([replace(s, zone="straight") for s in run])
    assert not sustained_exit_gain([run[0], replace(run[1], zone="straight"), run[2]])


def test_outside_preparation_requires_a_known_turn_continuous_line_and_reachable_entry():
    first = Sample(10., 35., 3., (1., 0.), "straight", .95, 0., False)
    middle = replace(first, time=10.4, lead=33.)
    last = replace(first, time=11., lead=30.)

    def choice(mid=middle, turn=40., seconds=4.):
        return select_method([first, mid, last], "straight", 5., 18., False, False, True,
                             known_turn=turn, time_to_brake=seconds)

    assert choice() == ("outside_carry", "outside_setup_for_corner")
    for pair in (choice(turn=0.), choice(turn=-40.), choice(seconds=2.),
                 choice(replace(middle, lateral=None)), choice(replace(middle, lateral=-2.))):
        assert pair[0] != "outside_carry"
    state = race()
    plan = attack_instruction(state, *choice(), 15.)
    assert plan["phase"] == "prepare" and plan["text"] == "保持外线。看出口能否并排。"
    state.assessment = NS(labels=NS(race_state="green", dynamics_state="stable", defend_state="clear"))
    policy = AttackOpportunities()
    for now in (10., 10.5):
        state.raw.update(session_time_s=now, steer=0.)
        method, reason = choice()
        pick = dict(id="duel", target=5, method=method, reason=reason, clock_s=now, lead_m=30.,
                    lateral_m=3., closing_mps=5., instruction=plan, text=plan["text"], runway_s=15.-now)
        state.decision_record = NS(arbitration={"attack_selection": pick}, actions=[])
        decision = NS(debug={"attack_selection": pick}, messages=[])
        cue = policy._tactical_cue(state, decision, {}, (), lambda _: 1.2)
    assert cue.text == plan["text"] and validate_attack_cue(cue.metadata, state, "NONE")
    state.raw["marshal_zone_flag"] = 3
    assert not validate_attack_cue(cue.metadata, state, "NONE", starting=False)
    state.raw["marshal_zone_flag"] = 1
    pick["method"] = "inside_outbrake"
    assert not validate_attack_cue(cue.metadata, state, "NONE", starting=False)


def test_measured_run_does_not_require_an_ers_deployment_budget():
    from asurada.attack_forecast import AttackForecast
    from phase3_attack_mode_regression import _state

    state = _state(gap_ahead=0.5, drs_available=False)
    state.track = "Miami"
    state.player.pit_status = "NONE"
    state.player.gap_confidence_ahead = "high"
    state.player.speed_kph = 260
    rival = replace(state.player, car_index=1, name="A", position=1, speed_kph=246)
    state.rivals = [rival]
    state.raw.update(
        result_status=2,
        pit_status_code=0,
        marshal_zone_flag=0,
        forecast_drs_allowed=False,
        ers_store_energy=240000,
    )
    model = AttackForecast()
    for i in range(25):
        state.raw["session_time_s"] = i * 0.1
        state.player.lap_distance_m = 3780 + 7 * i
        state.player.gap_ahead_s = 0.5 - 0.014 * i
        rival.lap_distance_m = state.player.lap_distance_m + 24 - 0.45 * i
        forecast = model.observe(state, True)
    assert forecast["recommended"]
    assert forecast["measured_closing_without_deployment"]
    assert not forecast["deployment_supported"]
