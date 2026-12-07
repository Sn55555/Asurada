import json

from asurada.decode import decode_snapshot
from asurada.tyre_forecast import wear_forecast
from test_tv_race_queries import race_state
from asurada.snapshot_contract import snapshot_payload
from asurada.models import StrategyDecision


def test_forecast_uses_fastest_wear_and_stint_boundaries(tmp_path):
    state = race_state()
    base = snapshot_payload(state, StrategyDecision([], record=state.decision_record))
    rows = []
    for lap in range(1, 5):
        row = dict(base, lap_number=lap, source_timestamp_ms=1000 * lap)
        row["player"] = dict(base["player"], tyre=dict(base["player"]["tyre"], age_laps=lap))
        row["raw"] = dict(base["raw"], lap_distance_m=10, track_length_m=5000, pit_status_code=0,
                          tyres_wear_pct=[30 + lap, 10, 10 + 4 * lap, 10 + 3 * lap])
        rows.append(row)
    (tmp_path / "session_log.20261127_060000.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows[:2]))
    # The first frame after crossing can lack CarDamage, with fresh wear a few metres later.
    incomplete = dict(rows[2], raw=dict(rows[2]["raw"], lap_distance_m=2, tyres_wear_pct=None))
    (tmp_path / "session_log.jsonl").write_text("".join(json.dumps(r) + "\n" for r in [incomplete, *rows[2:]]))
    thresholds = {"tyre_wear_warn": 58, "tyre_wear_box": 72}
    def forecast(row):
        return wear_forecast(decode_snapshot(row), thresholds, tmp_path)
    answer = forecast(rows[-1])
    assert answer.startswith("左前轮磨得最快，最近 3 圈每圈增加 4.0 个百分点")
    assert "34.0%" in answer and "约 18 圈到保胎线，约 25 圈到进站磨损线" in answer
    assert "あと2周で34.0%" in wear_forecast(decode_snapshot(rows[-1]), thresholds, tmp_path, language="ja")
    assert forecast(rows[1]) is None
    assert forecast(dict(rows[-1], session_epoch=100)) is None
    assert forecast(dict(rows[-1], raw=dict(rows[-1]["raw"], tyre_sets={"fitted_idx": 10}))) is None
