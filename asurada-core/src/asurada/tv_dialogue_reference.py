"""Find short source exchanges for the companion model, outside the race control path."""

from collections import Counter
from functools import lru_cache
from math import log1p
import re

from .tv_dialogue import tv_dialogue_lines


def _terms(text):
    text = re.sub("阿斯拉达|怎么回事|是什么意思|怎么样|你说的|我想知道|到底|究竟", " ", text)
    terms = set()
    for word in re.findall(r"[\u3400-\u9fff]+|[a-zA-Z]+", text.lower()):
        terms.update(word[i:i + 2] for i in range(len(word) - 1))
    return terms.difference({"怎么", "什么", "为什", "么办", "如何", "我的", "你的", "你能", "可以", "是不", "不是", "还是", "一个", "知道"})


@lru_cache(maxsize=1)
def _scene_index():
    scenes = []
    frequency = Counter()
    for card in tv_dialogue_lines().values():
        if card.needs_review:
            continue
        previous = next((t for t in reversed(card.turns) if t.end_ms <= card.start_ms), None)
        if previous and (previous.speaker == card.speaker or "［不明瞭］" in previous.japanese):
            previous = None
        cue = _terms(previous.chinese) if previous else set()
        reply = _terms(card.chinese)
        scenes.append((card, previous, cue, reply))
        frequency.update(cue | reply)
    weights = {term: log1p(len(scenes) / count) for term, count in frequency.items()}
    return scenes, weights


def companion_tv_examples(text):
    """Prefer the driver's preceding cue. A generic or unrelated turn gets no example."""
    terms = _terms(text[:256])
    if not terms:
        return []
    scenes, weights = _scene_index()
    ranked = []
    for card, previous, cue, reply in scenes:
        matches = terms & (cue | reply)
        if len(matches) < 2:
            continue
        score = sum(weights[t] * (1.5 if t in cue else 1) for t in matches)
        ranked.append((score, card, previous))
    examples = []
    ranked.sort(key=lambda entry: -entry[0])
    for score, card, previous in ranked:
        if score < ranked[0][0] * .8:
            break
        if any(item["reply"] == card.chinese for item in examples):
            continue
        item = {"source_id": card.line_id, "reply": card.chinese}
        if previous:
            item.update(previous_speaker=previous.speaker, previous_turn=previous.chinese)
        examples.append(item)
        if len(examples) == 2:
            break
    return examples
