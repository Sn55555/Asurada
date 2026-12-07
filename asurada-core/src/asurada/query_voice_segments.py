"""Ordered full-answer clips for interactive race radio."""
import re

from .race_voice_catalog import DRIVER_READINGS, key
from .race_translation import dialogue_cache_text


WHEELS = {"左前轮": "左フロント", "右前轮": "右フロント", "左后轮": "左リア", "右后轮": "右リア", "四轮": "4輪"}
FIXED = {
    "赛况分析超时了。": "状況分析が時間内に終わらなかった。",
    "这次赛况分析未能完成。": "今回は状況分析を完了できなかった。",
    "当前遥测不足以回答这个问题。": "今のテレメトリーだけでは判断できない。",
    "没听明白，请再说一次。": "聞き取れなかった。もう一度頼む。",
    "你问前车还是后车？": "前の車か、後ろの車か？",
    "你问的是轮胎寿命吗？": "タイヤ寿命のことか？",
    "请说轮胎还能撑几圈。": "タイヤがあと何周もつかと聞いてくれ。",
    "当前没有 DRS。": "今はDRSを使えない。",
    "当前有 DRS。": "今はDRSを使える。",
    "前车还没进直接进攻窗口。": "前の車はまだ直接攻撃できる距離にはいない。",
    "后车暂时还没进直接防守窗口。": "後ろはまだすぐに防御が必要な距離ではない。",
    "四轮磨损相同。": "4輪とも摩耗は同じだ。",
    "分轮磨损读数不全。": "各輪の摩耗データが揃っていない。",
}
for wheel, reading in WHEELS.items():
    if wheel != "四轮":
        FIXED[wheel + "磨损最高，"] = reading + "の摩耗が最大だ。"
    FIXED[wheel + "磨得最快，"] = reading + "の摩耗が一番速い。"


def japanese_clause(text):
    if text == "建议本圈进站。":
        return "この周にピットインを勧める。"
    m = re.fullmatch(r"建议第(\d+)圈进站。", text)
    if m:
        return f"{m[1]}周目のピットインを勧める。"
    m = re.fullmatch(r"进站窗口是第(\d+)到第(\d+)圈。", text)
    if m:
        return f"ピットウィンドウは{m[1]}周目から{m[2]}周目までだ。"
    if text in FIXED:
        return FIXED[text]
    m = re.fullmatch(r"([\d.]+)%。", text)
    if m:
        return f"{m[1]}パーセント。"
    m = re.fullmatch(r"(前车|后车) (.+) (领先|落后) ([\d.]+) 秒。", text)
    if m:
        side, name, relation, seconds = m.groups()
        driver = DRIVER_READINGS.get(name, "")
        if driver or name == side:
            position = "前" if relation == "领先" else "後ろ"
            subject = "前の車" if side == "前车" else "後ろの車"
            return f"{subject}{driver}は{seconds}秒{position}だ。"
    m = re.fullmatch(r"(.+?)磨损最高，([\d.]+)%。", text)
    if m and all(w in WHEELS for w in m[1].split("、")):
        return "、".join(WHEELS[w] for w in m[1].split("、")) + f"の摩耗が最大で{m[2]}%。"
    m = re.fullmatch(r"四轮平均磨损 ([\d.]+)%，这套 (.+?) 已跑 (\d+) 圈。", text)
    if m:
        return f"4輪の平均摩耗率は{m[1]}%。この{m[2]}で{m[3]}周走った。"
    m = re.fullmatch(r"最近 (\d+) 圈每圈增加 ([\d.]+) 个百分点。", text)
    if m:
        return f"直近{m[1]}周では1周あたり{m[2]}ポイント増えている。"
    m = re.fullmatch(r"照这个节奏，再跑两圈预计到 ([\d.]+)%。", text)
    if m:
        return f"このペースならあと2周で{m[1]}%の見込みだ。"
    m = re.fullmatch(r"按四轮平均磨损，约 (\d+) 圈到保胎线，约 (\d+) 圈到进站磨损线。", text)
    if m:
        return f"4輪平均では、温存の目安まで約{m[1]}周、摩耗によるピットの目安まで約{m[2]}周だ。"
    return None


def segments(text, language, catalog, known=None):
    # A supplied bilingual take already covers the entire utterance, including
    # any clauses added by the persona. Keep it verbatim.
    if known:
        translated = re.findall(r"[^。！？]+[。！？]?|[。！？]", known)
        original = re.findall(r"[^。！？]+[。！？]?|[。！？]", text)
        if len(translated) == len(original) and len(original) > 1:
            return [(key(t.strip()), t.strip(), False, c.strip()) for t, c in zip(translated, original)]
        return [(key(known), known, False, text)]
    clauses = re.findall(r"[^。！？]+[。！？]?|[。！？]", text)
    result = []
    prefix = ""
    for clause in clauses:
        clause = clause.strip()
        if not clause:
            continue
        if clause in ("注意。", "稳住。") and len(clauses) > 1 and not result:
            prefix += clause
            continue
        lead, sep, rest = clause.partition("，")
        parts = [lead + sep, rest] if sep and lead + sep in FIXED and rest else [clause]
        for part in parts:
            caption = prefix + part
            reading = part if language == "zh" else japanese_clause(part) or catalog.get(key(part), {}).get("ja")
            if prefix and reading:
                reading = (prefix if language == "zh" else prefix.replace("稳住。", "落ち着け。")) + reading
            prefix = ""
            result.append((key(reading or dialogue_cache_text(caption, language)), reading or caption, reading is None, caption))
    if prefix:
        result.append((key("dialogue-v1:" + prefix), prefix, True, prefix))
    return result
