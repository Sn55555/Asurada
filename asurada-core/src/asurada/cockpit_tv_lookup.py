"""Retrieve bounded first-TV evidence, carrying episode and relationship context between turns."""
from __future__ import annotations

import re
import unicodedata

from .cockpit_people import compact, named_in, relationship_pair
from .cockpit_asuka_story import relationship_story
from .cockpit_spoken_scenes import evidence_for_question, spoken_scene
from .cockpit_tv_season import BY_PAIR, DETAILS, EPISODES

UNKNOWN = ("そこまでの記録はない。", "没有这方面的记录。")
_EPISODE = re.compile(r"第\s*([零〇一二两三四五六七八九十百\d]+)\s*[集话話]")
_DIGITS = dict(zip("零一二三四五六七八九", range(10)), 两=2, 〇=0)
_NEXT = re.compile(r"下[一1]?[集话話]|接下来那一集")
_PREV = re.compile(r"上[一1]?[集话話]|前一[集话話]")
_LATER = re.compile(r"^(?:那|再|可)?(?:后来|然后|接下来|之后|最[后終终])")
_EARLIER = re.compile(r"^(?:那)?(?:最初|起初|之前|一开始)")
_OVA = re.compile(r"(?<![A-Za-z])(?:OVA|SIN|SAGA|ZERO|DOUBLE ONE)(?![A-Za-z])|续作|续集里|续篇", re.I)
_EP_SUMMARY = re.compile(r"^(?:初代(?:TV)?|动画|动漫|原作)?第[零〇一二两三四五六七八九十百\d]+[集话話](?:呢|啊|的?(?:内容|故事|剧情)|(?:是|主要)?(?:讲|说|演|发生)(?:了|的)?(?:什么|啥)(?:事|内容|故事)?(?:呢|吗)?)?$", re.I)
_WHICH_EP = re.compile(r"哪一?[集话話]|第几[集话話]")
_SINGING = re.compile(r"唱(?:过|了|起|着)?(?:那首|那支|什么|一首|生日)?歌|唱给|唱过的歌")
_STORY = re.compile(r"动画|动漫|原作|初代|当年|当时|那次|那场|那时|秘鲁|二世谷|二世古|富士冈|火球赛|北海道|大峡谷")


_GENERIC = {
    "雨胎", "送医", "道歉", "首秀", "联手", "抢跑", "推车", "爆胎", "换车体", "没油",
    "输血", "飞机", "唱歌", "单挑", "嫉妒", "前路", "车检", "密码", "放大镜", "赢了",
    "不加油", "不信任", "怪你", "和好", "运输", "运送", "直升机", "饭团", "生日歌",
    "看不见", "德国", "英国站", "绑架", "草赛", "车库", "许诺", "起落架", "演唱会", "自行车赛",
}


def episode_number(value):
    if value.isdecimal():
        return int(value) if len(value) <= 3 else -1
    if "十" in value:
        tens, _, ones = value.partition("十")
        if (tens and tens not in _DIGITS) or (ones and ones not in _DIGITS):
            return -1
        return 10 * (_DIGITS[tens] if tens else 1) + (_DIGITS[ones] if ones else 0)
    return _DIGITS.get(value, -1)


def response(scope=(), lines=(), *, allow_unknown=True):
    facts = dict(lines)
    if allow_unknown or not facts:
        facts[UNKNOWN[0]] = UNKNOWN[1]
    note = "自分と君の経験として、問いに合う事実だけを答える。場所や出来事で話し、出典や話数は口にしない。\n"
    note += "\n".join(f"{zh} ／ {ja}" for ja, zh in facts.items())
    return tuple(scope), note, facts


def episodes_reply(numbers, *, text="", pair=(), allow_unknown=True):
    scope = tuple(("ep", n) for n in numbers)
    if pair:
        scope += (("pair", *sorted(pair)),)
    details = [(ja, zh) for n in numbers for cues, ja, zh in DETAILS.get(n, ())
               if any(word.casefold() in text.casefold() for word in cues.split())]
    facts = details or [(EPISODES[n].ja, EPISODES[n].zh) for n in numbers]
    if _WHICH_EP.search(text) and len(numbers) == 1:
        # The origin stays in scope. Speak about where we were, as the navigator.
        if numbers[0] == 16:
            facts = [("ペルーの第2戦だ。君が崖の下で私の声を頼りにした時だ。",
                      "是在秘鲁第二站。你跌到山崖下，靠我的声音找到了我。")]
        allow_unknown = False
    return response(scope, facts, allow_unknown=allow_unknown)


def season_context(question, previous=(), prior_people=()):
    text = unicodedata.normalize("NFKC", compact(question))
    prior_eps = [v[1] for v in previous if isinstance(v, tuple) and v[0] == "ep"]
    prior_pair = next((frozenset(v[1:]) for v in previous if isinstance(v, tuple) and v[0] == "pair"), None)
    if _OVA.search(question):
        return response()
    scene_pending = ("clarify_scene", 16) in previous
    peruvian_scene = "秘鲁" in text or "莉塔" in text or "丽塔" in text
    if scene_pending:
        if re.fullmatch(r"(?:对|是|是的|没错|就是|是啊|对的|是啊没错|对就是|我说的是)?(?:在?秘鲁(?:那次|那场)?)?", text) and text:
            return episodes_reply([16], allow_unknown=False)
        if re.fullmatch(r"(?:不是|不对|错了|不是秘鲁|不是那次)", text):
            return response(lines=[("その時のことを、もう少し教えてくれ。", "再告诉我一点当时的情形。")], allow_unknown=False)
    if not (_EPISODE.search(text) or _WHICH_EP.search(text)):
        scene = spoken_scene(text, previous)
        if scene:
            choices, allow_unknown = evidence_for_question(scene, text)
            scope, note, lines = response((("spoken_scene", scene),), [line for _, line in choices],
                                          allow_unknown=allow_unknown)
            guide = "\n".join(f"{label} ／ {ja}" for label, (ja, _) in choices)
            return scope, note + "\n按对话中的具体动作，区分当场应答、自己的想法和行动理由。根据以下语境选回答。\n" + guide, lines
    if peruvian_scene and _SINGING.search(text) and not _EPISODE.search(text) and not _WHICH_EP.search(text):
        if re.search(r"歌词|哪几句|唱的是哪首|歌名|什么调|谁作曲", text):
            return response()
        return episodes_reply([16], allow_unknown=False)
    if _SINGING.search(text) and re.search(r"你.{0,6}(?:为什么|为何|当时|那时)|(?:为什么|为何)你", text) and not peruvian_scene and not _EPISODE.search(text) and not re.search(r"现在|给我唱|想唱", text):
        return response((("clarify_scene", 16),), [("ペルーで君が崖から落ちた時のことか？",
                        "你说的是秘鲁那次，你跌下山崖的时候吗？")], allow_unknown=False)
    if re.fullmatch(r"(?:是|在|我说的是)?秘鲁(?:呢)?", text):
        return response((("clarify_scene", 16),), [("ペルーで、私が歌った時のことか？", "你问的是在秘鲁，我唱歌的那次吗？")], allow_unknown=False)
    if _WHICH_EP.search(text) and prior_eps and re.fullmatch(r"(?:那|这|所以|当时|你说的)?(?:是|发生在|在)?(?:哪一?[集话話]|第几[集话話])(?:呢|啊|来着)?", text):
        return episodes_reply(prior_eps, text=text, allow_unknown=False)
    match = _EPISODE.search(text)
    if match:
        n = episode_number(match[1])
        if n not in EPISODES:
            return response()
        summary = _EP_SUMMARY.fullmatch(text) or re.search(r"讲了什么|发生了什么|主要内容|说的是什么|演了什么", text)
        if not summary:
            entry = EPISODES[n]
            cues = list(entry.cues) + [word for tags, _, _ in DETAILS.get(n, ()) for word in tags.split()]
            on_topic = any(word.casefold() in text.casefold() for word in cues)
            if not on_topic and not any(p.name in entry.people for p in named_in(text)):
                return response((("ep", n),))
        return episodes_reply([n], text=text, allow_unknown=not summary)
    if prior_eps and (_NEXT.search(text) or _PREV.search(text)):
        delta = 1 if _NEXT.search(text) else -1
        n = (max(prior_eps) if delta == 1 else min(prior_eps)) + delta
        return episodes_reply([n], allow_unknown=False) if n in EPISODES else response()

    people = {p.name for p in named_in(text)}
    story = relationship_story(text, previous, people, prior_people)
    if story is not None:
        scope, lines = story
        return response(scope, lines, allow_unknown=False)
    pair = relationship_pair(text)
    if people == {"史密斯", "布茨霍尔兹"} and re.search(r"(?:为什么|为何)(?:不再听|违抗|要?与.{2,10}决裂)", text):
        pair = frozenset(people)
    # A directed feeling is evidenced for Randoll. Do not invert it when the
    # speaker asks whom Asuka herself loved.
    if re.search(r"明日香(?:当时|那时)?(?:喜欢|暗恋)(?:谁|兰德尔)", text):
        return response()
    if re.search(r"谁(?:喜欢|暗恋)(?:菅生)?明日香|兰德尔(?:喜欢|暗恋)谁", text):
        pair = frozenset(("兰德尔", "明日香"))
    if pair:
        relation = BY_PAIR.get(pair)
        if relation:
            return response((("pair", relation.a, relation.b),), [(relation.ja, relation.zh)],
                            allow_unknown=False)
        return response()
    if not people and re.match(r"^(?:那|后来|当时|他|她|为什么|谁|结果)", text):
        people = set(prior_people)
    kin = re.search(r"(?:的)?(爸爸|父亲|妈妈|母亲|哥哥)(?:叫(?:什么|谁)|是谁)", text)
    if kin and (people or prior_eps or prior_pair):
        relatives = {
            "明日香": {"哥哥": "菅生修", "父亲": "菅生幸二郎"},
            "菅生修": {"父亲": "菅生幸二郎"}, "艾莲娜": {"父亲": "贾班"},
            "风见隼人": {"父亲": "风见广之", "母亲": "风见纯子"},
        }
        if len(people) == 1:
            name = next(iter(people))
            role = {"爸爸": "父亲", "妈妈": "母亲"}.get(kin[1], kin[1])
            relative = relatives.get(name, {}).get(role)
            if relative:
                r = BY_PAIR[frozenset((name, relative))]
                return response((("pair", r.a, r.b),), [(r.ja, r.zh)], allow_unknown=False)
        if re.match(r"^(?:那)?[他她]", text) or people:
            return response()
    if len(people) == 1 and re.search(r"怎么认识|怎么遇到|怎么结识|初次见面|第一次见到|第一次见面", text):
        meeting = {"加贺": 5, "大友让二": 6, "莉塔": 15, "兰德尔": 27, "艾莲娜": 29}
        n = meeting.get(next(iter(people)))
        if n:
            return episodes_reply([n], pair=people | {"风见隼人"}, allow_unknown=False)
    follow_pair = prior_pair if prior_pair and (not people or people <= prior_pair) else None
    prior_relation = BY_PAIR.get(follow_pair)
    contextual = bool(prior_eps or prior_relation)
    scores = {}
    for n, entry in EPISODES.items():
        terms = list(entry.cues)
        for detail, _, _ in DETAILS.get(n, ()):
            terms.extend(detail.split())
        cues = [word for word in set(terms) if word.casefold() in text.casefold()]
        if not cues:
            continue
        # A single generic race word must not take over live telemetry, an
        # unrelated cartoon character's question, or an open conversation.
        overlap = people & entry.people
        anchored = bool(overlap or (prior_relation and n in prior_relation.episodes))
        if people and not anchored and people != {"风见隼人"}:
            continue
        if not anchored and not contextual and all(word in _GENERIC for word in cues) and not _STORY.search(text):
            continue
        points = sum(min(6, len(word)) for word in cues)
        scores[n] = points + 2 * len(overlap) + int(n in prior_eps)
    if scores:
        best = max(scores.values())
        numbers = [n for n, score in scores.items() if score == best][:3]
        return episodes_reply(numbers, text=text, pair=follow_pair)
    if len(people) == 2 and re.search(r"听命|结怨|保护|劝|对手|队友|朋友|教|帮|矛盾|信任|从前|以前", text):
        relation = BY_PAIR.get(frozenset(people))
        if relation:
            return response((("pair", relation.a, relation.b),), [(relation.ja, relation.zh)])
    later = _LATER.match(text)
    earlier = _EARLIER.match(text)
    if prior_relation and (later or earlier):
        options = list(prior_relation.episodes)
        if not options:
            return response()
        if later:
            after = [n for n in options if not prior_eps or n > max(prior_eps)]
            if not after:
                return response()
            n = (after[0] if prior_eps else after[-1])
        else:
            n = options[0]
        return episodes_reply([n], pair=follow_pair, allow_unknown=False)
    if prior_relation and not people and re.match(r"^(?:那|他|她|为什么|怎么)", text):
        lines = [(prior_relation.ja, prior_relation.zh)]
        return response((("pair", prior_relation.a, prior_relation.b),), lines)
    # A pronoun or short follow-up can stay within the last event. A fresh
    # person/topic starts its own lookup; it must not inherit a different race.
    if prior_eps and not people and re.match(r"^(?:那|当时|为什么|怎么|谁|他|她|后来|然后)", text):
        if later and re.fullmatch(r"(?:那)?(?:后来|然后|接下来|之后)(?:呢|怎么样了|发生了什么)?", text):
            n = max(prior_eps) + 1
            return episodes_reply([n], allow_unknown=False) if n in EPISODES else response()
        return episodes_reply(prior_eps, text=text, pair=follow_pair)
    if _WHICH_EP.search(text):
        return response(lines=[("どの出来事のことだ？", "你指的是哪件事？")], allow_unknown=False)
    return None
