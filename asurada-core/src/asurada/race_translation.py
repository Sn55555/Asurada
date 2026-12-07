"""Check time gaps in Japanese before speaking or reusing a free translation."""
import re
import unicodedata
from decimal import Decimal


def has_timed_gap(text):
    return bool(re.search(r"[0-9]\s*秒", text) and re.search(r"前车|后车|领先|落后|差距|车距", text))


def dialogue_cache_text(text, language):
    version = "dialogue-gap-v2:" if language == "ja" and has_timed_gap(text) else "dialogue-v1:"
    return version + text


def japanese_radio_reading(text):
    # The speech model sometimes joins a kanji surname to the digits and drops
    # the decimal point. Supply kana to the synthesizer; retain digits in captions.
    text = text.replace("後車", "後ろの車、").replace("前車", "前の車、").replace("角田", "ツノダ")
    text = re.sub(r"(ツノダ)(?=\s*[0-9])", r"\1は、", text)
    digits = ("ゼロ", "いち", "にい", "さん", "よん", "ご", "ろく", "なな", "はち", "きゅう")
    return re.sub(r"(?<![0-9.])0\.([0-9]+)\s*秒",
                  lambda m: "ゼロてん、" + "".join(digits[int(c)] for c in m[1]) + "秒", text)


_GAP_TOKEN = re.compile(r"(?P<front>前车|前の車|前車|先行車|前方|前走車|前の)|"
                        r"(?P<rear>后车|後ろの車|後続車|後車|後方|後ろの)|"
                        r"(?P<seconds>[0-9]+(?:\.[0-9]+)?)\s*秒")


def _gaps_by_car(text):
    side = None
    result = {"front": [], "rear": []}
    for token in _GAP_TOKEN.finditer(text):
        if token.lastgroup == "seconds":
            if side:
                result[side].append(Decimal(token["seconds"]))
        else:
            side = token.lastgroup
    return result


def gap_translation_error(source, japanese):
    gaps = re.findall(r"([0-9]+(?:\.[0-9]+)?)\s*秒", source)
    if not has_timed_gap(source):
        return None
    translated = unicodedata.normalize("NFKC", japanese)
    if "防守" in source and not re.search(r"守|ディフェン|防御|ブロック|抑え", translated):
        return "Keep the instruction to defend, using the racing term 守り or ディフェンス."
    seconds = re.findall(r"([0-9]+(?:\.[0-9]+)?)\s*秒", translated)
    if sorted(map(Decimal, gaps)) != sorted(map(Decimal, seconds)):
        return "Keep each original gap exactly, in Arabic digits followed by 秒."
    expected = _gaps_by_car(source)
    actual = _gaps_by_car(translated)
    if (all(expected.values()) and actual != expected
            or expected["front"] and not expected["rear"] and actual["rear"]
            or expected["rear"] and not expected["front"] and actual["front"]):
        return "Associate each gap with its original car. Identify both the car ahead and the car behind."
    if not re.search(r"圈|周|ラップ|lap", source, re.I) and re.search(r"ラップ|[先前今次毎\d]周", translated):
        return "Remove the invented lap reference."
    if not re.search(r"追|逼近|迫近|缩[小短]|收窄|拉近", source) and re.search(
        r"追い?[付つ]い|追い上げ|差を(?:詰め|縮め)|差が縮", translated
    ):
        return "Remove the invented closing trend. Describe the current gap only."
    return None
