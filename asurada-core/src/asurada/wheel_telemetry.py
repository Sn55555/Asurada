"""F1 25 wire-order wheel values and the tyre damage advisory threshold."""
from __future__ import annotations

import math

WHEEL_INDEX = {"rl": 0, "rr": 1, "fl": 2, "fr": 3}
WHEEL_ORDER_VERSION = "f1-wire-rl-rr-fl-fr-v1"
WHEEL_NAMES = {"rl": "左后轮", "rr": "右后轮", "fl": "左前轮", "fr": "右前轮"}
WHEEL_NAMES_JA = {"rl": "左リア", "rr": "右リア", "fl": "左フロント", "fr": "右フロント"}
TYRE_DAMAGE_WARNING_PCT = 35
TYRE_WEAR_ALERT = "TYRE_WEAR_ALERT"
TYRE_DAMAGE = "TYRE_DAMAGE"
_WHEEL_POSITIONS = {"rl": "左后", "rr": "右后", "fl": "左前", "fr": "右前"}
_DIGITS = "零一二三四五六七八九"


def wheel_value(values, wheel: str) -> float | None:
    index = WHEEL_INDEX[wheel]
    if not isinstance(values, (list, tuple)) or len(values) <= index:
        return None
    value = values[index]
    if type(value) in (int, float) and math.isfinite(value):
        return float(value)
    return None


def tyre_damage_values(values) -> dict[str, float]:
    result = {}
    for wheel in WHEEL_INDEX:
        value = wheel_value(values, wheel)
        if value is not None and 0 <= value <= 100:
            result[wheel] = value
    return result


def tyre_wear_report(tyre, wear, language="zh"):
    ja = language == "ja"
    summary = (f"4輪の平均摩耗率は{tyre.wear_pct:.1f}%。{tyre.compound}で{tyre.age_laps}周走行。"
               if ja else f"四轮平均磨损 {tyre.wear_pct:.1f}%，这套 {tyre.compound} 已跑 {tyre.age_laps} 圈。")
    if len(wear) != 4:
        return ("各輪の摩耗率は確認できない。" if ja else "分轮磨损读数不全。") + summary
    peak = max(wear.values())
    leaders = [wheel for wheel, value in wear.items() if value == peak]
    if len(leaders) == 4:
        return ("4輪とも同じ。" if ja else "四轮磨损相同。") + summary
    names = WHEEL_NAMES_JA if ja else WHEEL_NAMES
    wheels = "、".join(names[wheel] for wheel in leaders)
    return (f"{wheels}の摩耗が最大で{peak:.1f}%。" if ja else f"{wheels}磨损最高，{peak:.1f}%。") + summary


def tyre_damage_report(damage_values, wear_values, language="zh"):
    damage, wear = tyre_damage_values(damage_values), tyre_damage_values(wear_values)
    ja = language == "ja"
    if len(damage) != 4 or len(wear) != 4:
        return "タイヤの損傷を判定できるデータが揃っていない。" if ja else "分轮损伤或磨损读数不全，暂不能判断轮胎损伤。"
    affected = [wheel for wheel in WHEEL_INDEX if damage[wheel] - wear[wheel] > 1]
    if not affected:
        return "摩耗を超えるタイヤ損傷の数値は確認できない。" if ja else "四轮均未见超出正常磨损的额外损伤读数。"
    if ja:
        return "。".join(f"{WHEEL_NAMES_JA[w]}、損傷{damage[w]:g}パーセント、摩耗{wear[w]:g}パーセント"
                        for w in affected) + "。"
    return "。".join(f"{WHEEL_NAMES[w]}损伤读数 {damage[w]:g}%，磨损 {wear[w]:g}%" for w in affected) + "。"


def spoken_percent(value):
    number = round(value)
    if number == 100:
        return "百分之一百"
    tens, ones = divmod(number, 10)
    if tens == 0:
        return f"百分之{_DIGITS[ones]}"
    return "百分之" + ("" if tens == 1 else _DIGITS[tens]) + "十" + (_DIGITS[ones] if ones else "")


def tyre_alert(damage_values, wear_values) -> tuple[str, str] | None:
    damage = tyre_damage_values(damage_values)
    wear = tyre_damage_values(wear_values)
    # The game reports damage as an integer and wear as a float. A difference
    # within one point can come from quantization, and missing wear is unknown.
    damaged = {wheel: value for wheel, value in damage.items()
               if wheel in wear and value - wear[wheel] > 1 and value >= TYRE_DAMAGE_WARNING_PCT}
    if damaged:
        wheel = max(damaged, key=damaged.get)
        return TYRE_DAMAGE, f"轮胎受损。{WHEEL_NAMES[wheel]}，{spoken_percent(damaged[wheel])}。"
    if wear and max(wear.values()) >= TYRE_DAMAGE_WARNING_PCT:
        wheel = max(wear, key=wear.get)
        return TYRE_WEAR_ALERT, f"{_WHEEL_POSITIONS[wheel]}这条胎，磨损{spoken_percent(wear[wheel])}。"
    return None
