"""The first-season background supplied to the cockpit on every model turn."""
from functools import lru_cache
import re

from .cockpit_asuka_story import DEBUT_AGES, FIRST_MEETING, MOMENTS, SPANISH_HEART_RATE
from .cockpit_conversation_facts import FINAL_SECOND, FINAL_THIRD, FINAL_YEAR
from .cockpit_people import PEOPLE, compact, named_in
from .cockpit_persona import ORIGINS
from .cockpit_spoken_scenes import scene_evidence
from .cockpit_tv_lookup import UNKNOWN
from .cockpit_tv_season import DETAILS, EPISODES, RELATIONS
from .cockpit_tv_world import GLOSSARY, TV_WORLD, world_context


@lru_cache(maxsize=1)
def standing_background():
    """Use the same reviewed entries as factual lookups; keep the prefix stable."""
    parts = [TV_WORLD, ORIGINS, "私が君と出会った人々。括弧の前は君が中国語で呼ぶ名前だ。"]
    parts.extend(f"{p.name}（{p.japanese}） {p.biography[0]} ／ {p.biography[1]}" for p in PEOPLE)
    parts.append("私たちを結ぶ関係。ここで「君」はハヤト、「私」はアスラーダだ。")
    parts.extend(f"{r.a}・{r.b}　{r.ja}" for r in RELATIONS)
    parts.append("私と君の最初のシーズンを、起きた順に思い返す。")
    for number, event in sorted(EPISODES.items()):
        parts.append(event.ja + "".join(ja for _, ja, _ in DETAILS.get(number, ())))
    parts.extend((FINAL_YEAR[0], FINAL_SECOND[0], FINAL_THIRD[0]))
    parts.append("あすかと君が一緒に歩んできた道。")
    parts.extend(ja for _, ja, _ in MOMENTS.values())
    parts.extend((FIRST_MEETING[0], DEBUT_AGES[0], "スペインの賭けの時。" + SPANISH_HEART_RATE[0]))
    parts.append("チーム、家族、私の車体について覚えていること。")
    parts.extend(dict.fromkeys(ja for _, pairs in GLOSSARY for ja, _ in pairs))
    for scene, title in (("peru", "ペルーで歌を覚えた時"), ("transfer", "英国で移植を拒んだ時"),
                         ("germany", "ドイツでの減速指示と、事故後に君と話した時")):
        parts.append(title)
        for _, situation, (ja, _) in scene_evidence(scene):
            parts.append(f"{situation}　{ja}")
    parts.append("人の心の内を見たとは言わない。知っている関係と実際の出来事を結び、君が今聞いたことに自分の言葉で答える。"
                 "中国語の字幕でも人名は君が呼ぶ表記を使う。君のゲームの走りを問われた時は、その走行の記録だけを使う。")
    return "\n".join(parts)


def _bigrams(text):
    return {text[i:i+2] for i in range(len(text)-1)}


@lru_cache(maxsize=1)
def _story_index():
    entries = []
    for r in RELATIONS:
        entries.append(((r.a, r.b), (), r.ja, r.zh))
    for number, event in EPISODES.items():
        entries.append((event.people, event.cues, event.ja, event.zh))
        for cues, ja, zh in DETAILS.get(number, ()):
            entries.append((event.people, cues.split(), ja, zh))
    for _, ja, zh in MOMENTS.values():
        entries.append(({"风见隼人", "明日香"} | {p.name for p in named_in(zh)}, (), ja, zh))
    return [(frozenset(people), cues, _bigrams(zh), ja, zh) for people, cues, ja, zh in entries]


def _related(question):
    people = {p.name for p in named_in(question)}
    words = _bigrams(compact(question))
    scores = []
    for names, cues, terms, ja, zh in _story_index():
        mentions = len(names & people)
        hints = sum(len(cue) for cue in cues if cue in question)
        overlap = len(terms & words)
        if mentions or hints or overlap >= 2:
            scores.append((4 * mentions + 2 * hints + overlap, ja, zh))
    scores.sort(key=lambda item: item[0], reverse=True)
    return [(ja, zh) for _, ja, zh in scores[:4]]


_EXACT = re.compile(r"原话|原句|一字不差|逐字|第.{1,4}[集话話]|哪一?集|是否有记录")
_LIMIT = re.compile(r"无法确认|没有.{0,8}记录|无法确定|不能确认|需要另外核实|听不见|再说一次|你指的是")


def narrative_context(question, previous=()):
    """Let the model narrate supported story/relationship facts with the full background."""
    scope, note, lines = world_context(question, previous)
    kinds = {v[0] for v in scope if isinstance(v, tuple)}
    if not note or not scope or kinds & {"cockpit_fact", "clarify_scene", "spoken_scene"} or _EXACT.search(question):
        return scope, note, lines
    evidence = [(ja, zh) for ja, zh in lines.items() if ja != UNKNOWN[0]]
    if (lines and not evidence) or any(_LIMIT.search(zh) for _, zh in evidence):
        return scope, note, lines
    # Fixed glossary answers include finish order and team jobs. Keep direct
    # lookups precise while allowing stories about the same people to span scenes.
    if not kinds and lines and not re.search(r"怎么|为什么|讲|聊|回忆|那时|后来|经过|一起|分别|之间|有什么联系", question):
        return scope, note, lines
    facts = dict(evidence)
    for ja, zh in _related(question):
        facts.setdefault(ja, zh)
    guide = ("君の問いへの手掛かり。最初に問われた相手や行動を確かめ、関係のある出来事だけを結んで答える。"
             "二つ聞かれたら両方に答え、そこで言い切る。資料の文は必要なところだけ使う。"
             "人間関係について聞かれた時、問われていない着順や後日談まで続けない。日本語と中国語字幕で、誰が何をしたかを揃える。")
    if not evidence and note:
        guide += "\n" + note
    guide += "".join(f"\n{zh} ／ {ja}" for ja, zh in facts.items())
    return scope, guide, {}
