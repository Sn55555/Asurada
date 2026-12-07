"""Keep a target's feasible line separate from the decision to recommend it."""
from __future__ import annotations

from .model_input_quality import prepare_model_inputs
from .model_output_quality import finite_number, regression_score
from .model_temporal_features import closing_rate_from_recent_history
from .model_runtime import ResourceRiskModelRuntime, build_runtime_feature_row


def direct_front(state):
    if state.player.position <= 1:
        return None
    rivals = [r for r in state.rivals if r.position == state.player.position - 1]
    if len(rivals) == 1 and rivals[0].pit_status == "NONE" and "not_racing" not in rivals[0].status_tags:
        return rivals[0]
    return None


def front_gap_rate(state, history):
    if len(history) < 2:
        return None
    previous = history[-2]
    times = [s.raw.get("session_time_s") for s in (previous, state)]
    if not all(finite_number(t) for t in times) or not 0 < times[1] - times[0] <= .65:
        return None
    before, now = direct_front(previous), direct_front(state)
    if before is None or now is None or before.car_index != now.car_index:
        return None
    if (previous.session_uid, previous.session_epoch) != (state.session_uid, state.session_epoch):
        return None
    if any(s.player.gap_confidence_ahead != "high" or not finite_number(s.player.gap_ahead_s) for s in (previous, state)):
        return None
    return closing_rate_from_recent_history(recent_states=[previous, state], current_gap=state.player.gap_ahead_s,
                                            current_session_time_s=times[1], gap_side="ahead")


class FrontAttackModelRuntime(ResourceRiskModelRuntime):
    """Binary LightGBM score trained on the immediate car ahead, in the player's view."""

    def _load_assets(self):
        super()._load_assets()
        if self.enabled:
            threshold = self._report["selected_threshold"]
            if not isinstance(threshold, (float, int)) or not 0 < threshold < 1:
                raise ValueError("invalid_attack_model_threshold")
            self.threshold = float(threshold)

    def predict_score(self, *, state, context):
        front = direct_front(state)
        result = dict(model=self.name, admission_mode=self.mode, enabled=False,
                      target=front.car_index if front else None, session_uid=state.session_uid,
                      epoch=state.session_epoch, stamp=state.source_timestamp_ms)
        if not self.enabled:
            return dict(result, disabled_reason=self.disabled_reason)
        gap = state.raw.get("official_gap_ahead_s")
        if (front is None or state.player.gap_confidence_ahead != "high"
                or state.raw.get("official_gap_confidence_ahead") != "high"
                or not finite_number(gap) or gap <= 0):
            return dict(result, disabled_reason="no_identified_official_front_gap")
        row, quality = prepare_model_inputs(build_runtime_feature_row(state=state, context=context), self._feature_columns)
        if quality["absent_columns"] or quality["unavailable_features"]:
            return dict(result, disabled_reason="missing_model_inputs", input_quality=quality)
        if not all(finite_number(row[k]) for k in ("front_rival_speed_kph", "front_rival_speed_delta")):
            return dict(result, disabled_reason="missing_rival_speed")
        unknown = [name for name, vocab in self._encoder.codes.items() if row[name] not in vocab]
        try:
            prediction = self._booster.predict(self._encoder.encode(row), num_iteration=self._best_iteration(), num_threads=1)
            score = regression_score(prediction)
            if not 0 <= score <= 1:
                raise ValueError("invalid probability")
        except Exception as exc:
            return dict(result, disabled_reason="invalid_model_output", error_type=type(exc).__name__)
        return dict(result, enabled=True, score=score, threshold=self.threshold, positive=score >= self.threshold,
                    unknown_categories=unknown)


def resolve_attack(state, route, unstable, admitted):
    """Resolve a single snapshot; only explicitly admitted, same-car scores can vote."""
    target = route.get("target")
    window = "available" if route.get("window_supported") else "closed"
    reason = route["reason"]
    if reason == "race_or_telemetry_unavailable":
        window = "unavailable"
    applied = {}
    if unstable:
        window, reason = "closed", "confirmed_instability"
    elif "window_supported" in route:
        for name, prediction in admitted.items():
            if (prediction.get("enabled") and prediction.get("target") == target and target is not None
                    and (prediction["session_uid"], prediction["epoch"], prediction["stamp"])
                    == (state.session_uid, state.session_epoch, state.source_timestamp_ms)):
                applied[name] = prediction
        opportunity = applied.get("attack_opportunity")
        if opportunity is not None:
            window = "available" if opportunity["positive"] else "closed"
            if window == "closed":
                reason = "attack_opportunity_below_threshold"
    instruction = route.get("instruction") or {}
    intent = "hold"
    if window == "available" and route.get("method") and instruction:
        intent = instruction["phase"]
        commit = applied.get("front_attack_commit")
        if intent == "commit" and commit is not None and not commit["positive"]:
            intent, reason = "hold", "attack_commit_below_threshold"
    final = route
    if (route.get("method") and intent == "hold") or unstable:
        final = dict(route, method=None, instruction=None, text=None, label=None, reason=reason)
    assessment = dict(target=target, route_method=route.get("method"), route_reason=route["reason"],
                      window=window, intent=intent, reason=reason, applied=applied)
    return final, assessment
