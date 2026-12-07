from types import SimpleNamespace as NS

import pytest

from asurada.attack_decision import front_gap_rate, resolve_attack
from asurada.model_admission import ModelAdmissionPolicy


def snapshot(t=1.0, gap=.4, car=5, epoch=0):
    return NS(session_uid="race", session_epoch=epoch, source_timestamp_ms=int(t*1000),
              player=NS(position=3, gap_confidence_ahead="high", gap_ahead_s=gap),
              rivals=[NS(position=2, car_index=car, pit_status="NONE", status_tags=[])],
              raw={"session_time_s": t})


def route(method="outside_carry", phase="commit", window=True):
    return dict(target=5, method=method, reason="observed_line",
                instruction={"phase": phase} if method else None, window_supported=window)


def score(positive, **overrides):
    return dict(dict(enabled=True, positive=positive, target=5, session_uid="race",
                     epoch=0, stamp=1000), **overrides)


def test_window_can_exist_before_any_line_is_identified():
    pick, result = resolve_attack(snapshot(), route(method=None), False, {})
    assert (result["window"], result["intent"], pick["method"]) == ("available", "hold", None)


def test_shadow_weights_cannot_veto_line_and_active_opportunity_can():
    votes = {"attack_opportunity": score(False)}
    _, baseline = resolve_attack(snapshot(), route(), False, ModelAdmissionPolicy().active_scores(votes))
    assert (baseline["intent"], baseline["applied"]) == ("commit", {})
    pick, result = resolve_attack(snapshot(), route(), False, votes)
    assert result["route_method"] == "outside_carry" and result["window"] == "closed"
    assert not pick["method"] and not pick["instruction"] and not pick["text"]


@pytest.mark.parametrize("phase,expected", [("prepare", "prepare"), ("commit", "hold")])
def test_commit_model_only_gates_commitment(phase, expected):
    pick, result = resolve_attack(snapshot(), route(phase=phase), False,
                                  {"front_attack_commit": score(False)})
    assert result["window"] == "available" and result["intent"] == expected
    assert bool(pick["method"]) == (expected == "prepare")


@pytest.mark.parametrize("changed", [dict(target=9), dict(epoch=1), dict(stamp=999),
                                     dict(session_uid='other'), dict(enabled=False)])
def test_different_car_or_frame_cannot_vote(changed):
    pick, result = resolve_attack(snapshot(), route(), False, {"attack_opportunity": score(False, **changed)})
    assert result["applied"] == {} and pick["method"] == "outside_carry"


def test_model_cannot_invent_line_or_overrule_missing_geometry_and_instability():
    votes = {"attack_opportunity": score(True), "front_attack_commit": score(True)}
    pick, result = resolve_attack(snapshot(), dict(target=5, method=None, reason="awaiting_pair_evidence"), False, votes)
    assert result["window"] == "closed" and not pick["method"] and not result["applied"]
    pick, result = resolve_attack(snapshot(), route(), True, votes)
    assert not pick["method"] and not result["applied"] and result["reason"] == "confirmed_instability"


def test_gap_rate_requires_a_continuous_official_pair():
    now = snapshot(gap=.35)
    before = snapshot(t=.9, gap=.4)
    assert front_gap_rate(now, [before, now]) == pytest.approx(.5)
    for invalid in (snapshot(t=.9, car=6), snapshot(t=.9, epoch=1), snapshot(t=.1),
                    snapshot(t=.9, gap=float('nan'))):
        assert front_gap_rate(now, [invalid, now]) is None


@pytest.mark.parametrize("raw_score,enabled,positive", [
    (.79999, True, False), (.8, True, True), (float("nan"), False, None), (1.1, False, None),
])
def test_attack_probabilities_use_unrounded_binary_thresholds(monkeypatch, raw_score, enabled, positive):
    from asurada import attack_decision

    state = snapshot()
    state.raw.update(official_gap_confidence_ahead="high", official_gap_ahead_s=.4)
    row = dict(front_rival_speed_kph=160, front_rival_speed_delta=8, next_track_segment="unseen")
    model = object.__new__(attack_decision.FrontAttackModelRuntime)
    model.name, model.mode, model._enabled = "attack_opportunity", "observe", True
    model.threshold, model._feature_columns = .8, list(row)
    model._encoder = NS(codes={"next_track_segment": {"known": 0}}, encode=lambda r: r)
    model._report = {}
    model._booster = NS(predict=lambda *args, **kwargs: [raw_score])
    monkeypatch.setattr(attack_decision, "build_runtime_feature_row", lambda **kw: row)
    result = model.predict_score(state=state, context=None)
    assert result["enabled"] == enabled and result.get("positive") == positive
    if enabled:
        assert result["score"] == raw_score and result["unknown_categories"] == ["next_track_segment"]
