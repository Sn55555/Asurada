"""TV-series Chinese name hints and conservative resolution of spoken person queries.

The team roster is from https://www.cyber-formula.net/tv/team/ (all human entries).
Family and story characters are from the TV episode outlines. Aliases include the
Chinese spellings used by the project. Misrecognitions are never vocabulary hints.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from difflib import SequenceMatcher
import re


@dataclass(frozen=True)
class Person:
    name: str
    japanese: str
    aliases: tuple
    biography: tuple


def person(name, japanese, aliases, ja, zh):
    return Person(name, japanese, tuple(dict.fromkeys([name, *aliases.split()])), (ja, zh))


PEOPLE = (
    person("明日香", "あすか", "菅生明日香", "あすかは君の幼なじみだ。スゴウのオーナー代理として、君を支えてきた。", "明日香是你的青梅竹马，也是一路支持你的菅生车队老板代理。"),
    person("菅生修", "菅生修", "奈特舒马赫 奈特修马赫 骑士舒马赫 修马赫 舒马赫", "菅生修はあすかの兄だ。ナイト・シューマッハを名乗った。", "菅生修是明日香的哥哥，化名奈特·舒马赫。"),
    person("风见隼人", "風見ハヤト", "隼人 风见隼斗 隼斗", "風見ハヤトは私のドライバー、君だ。", "风见隼人就是我的车手，也就是你。"),
    person("风见广之", "風見広之", "广之", "風見広之は君の父で、私の開発者だ。", "风见广之是你的父亲，也是我的开发者。"),
    person("风见纯子", "風見純子", "纯子", "風見純子は君の母だ。", "风见纯子是你的母亲。"),
    person("菅生幸二郎", "菅生幸二郎", "幸二郎", "菅生幸二郎はスゴウのオーナーで、修とあすかの父だ。", "菅生幸二郎是菅生车队的老板，也是修和明日香的父亲。"),
    person("城之内美纪", "城之内みき", "城之内美琪 美纪 美琪", "城之内みきはスゴウのチーフメカニックだ。", "城之内美纪是菅生车队的首席机械师。"),
    person("角良平", "角良平", "良平", "角良平はスゴウのメカニックだ。", "角良平是菅生车队的机械师。"),
    person("牧伸介", "牧伸介", "伸介", "牧伸介はスゴウのコンピューター担当だ。", "牧伸介负责菅生车队的计算机系统。"),
    person("车田铁一郎", "車田鉄一郎", "车田 铁一郎", "車田鉄一郎はスゴウの監督だ。", "车田铁一郎是菅生车队的监督。"),
    person("新条直辉", "新条直輝", "新条 直辉", "新条直輝はアオイフォーミュラのドライバーで、君のライバルだ。", "新条直辉是葵车队的车手，也是你的对手。"),
    person("葵今日子", "葵今日子", "今日子", "葵今日子はアオイのオーナーだ。", "葵今日子是葵车队的老板。"),
    person("片桐诚", "片桐誠", "片桐", "片桐誠はアオイフォーミュラのメカニックだ。", "片桐诚是葵车队的机械师。"),
    person("加贺", "加賀", "布里德加贺 加贺城太郎", "ブリード加賀は君に草レースの駆け引きを教えたドライバーだ。", "布里德·加贺是教过你非正式比赛技巧的车手。"),
    person("大友让二", "大友譲二", "大友 让二", "大友譲二はアルバトロスのドライバーだ。", "大友让二是信天翁车队的车手。"),
    person("兰德尔", "ランドル", "兰德 兰德尔少爷 卡尔里希特冯兰德尔", "ランドルはユニオンセイバーのドライバーで、君と同じ十四歳だ。", "兰德尔是联合救世车队的车手，和你同为十四岁。"),
    person("格雷森", "グレイスン", "乔治格雷森 格雷逊", "グレイスンはランドル家の執事だ。", "格雷森是兰德尔家的管家。"),
    person("古德里安", "グーデリアン", "杰基古德里安 古德利安", "グーデリアンはスタースタンピードのドライバーだ。", "古德里安是 Star Stampede 车队的车手。"),
    person("布茨霍尔兹", "ブーツホルツ", "布茨霍尔茨 布兹霍尔兹 布茨 埃德利布茨霍尔兹", "ブーツホルツはミッシング・リンクのドライバーだ。", "布茨霍尔兹是 Missing Link 车队的车手。"),
    person("海涅尔", "ハイネル", "海因尔 弗兰茨海涅尔", "ハイネルはS.G.M.のドライバーだ。", "海涅尔是 S.G.M. 车队的车手。"),
    person("日吉明", "日吉明", "日吉", "日吉明は富士岡でG.S.Xに乗る予定だったドライバーだ。", "日吉明是原定在富士冈驾驶 G.S.X 的车手。"),
    person("洛佩", "ロペ", "皮塔利亚洛佩", "ロペはA.G.S.のドライバーだ。", "洛佩是 A.G.S. 车队的车手。"),
    person("史密斯", "スミス", "斯密斯", "スミスは私のシステムを軍事利用しようとした人物だ。", "史密斯企图将我的系统用于军事。"),
    person("约翰克里夫", "ジョン・クリーブ", "约翰 克里夫 约翰克利夫", "ジョンは元世界王者だ。君はアメリカで彼の自転車レースを見た。", "约翰是前世界冠军。你在美国看过他参加自行车赛。"),
    person("莉塔", "リタ", "丽塔 莉达", "リタはペルーで君と誕生日の約束を交わしたファンだ。", "莉塔是在秘鲁和你定下生日约定的车迷。"),
    person("艾莲娜", "エレナ", "埃琳娜 艾琳娜 艾蕾娜", "エレナはギャバンの娘で、ファイアーボールへの出場を君に頼んだ。", "艾莲娜是贾班的女儿，她曾请你一起参加火球赛。"),
    person("贾班", "ギャバン", "贾邦", "ギャバンはエレナの父で、ファイアーボールの主催者だ。", "贾班是艾莲娜的父亲，也是火球赛的主办人。"),
    person("格雷", "グレイ", "格雷机械师", "グレイは君がクラッシュレースで出会ったメカニックだ。", "格雷是你参加撞车赛时遇到的机械师。"),
)

ALIASES = {alias: p for p in PEOPLE for alias in p.aliases}
HINTS = tuple(ALIASES)
_NAME_PATTERN = re.compile("|".join(map(re.escape, sorted(HINTS, key=len, reverse=True))))
# The driver confirmed these two spellings came from saying 明日香.
OBSERVED = {"明翔": "明日香", "明日祥": "明日香"}
_PUNCT = re.compile(r"[\s，。！？、？,.!?'’·・：:]+")
_PREFIX = re.compile(r"^(?:阿斯拉达|阿斯拉|请问|请告诉我|你能告诉我|告诉我|你知道|你还记得|你记得|我问的是|我说的是|所以|那么|那(?!个|台|辆|位|时|场|天|一|年))+")
_ID = re.compile(r"^([\w]{1,18}?)(?:他|她)?(?:到底|究竟)?(?:是谁|是什么人|是个什么人|是哪位|是做什么的|是干什么的|是什么身份|的身份是什么)(?:啊|呀|呢|吗|来着)*$")
_REVERSE = re.compile(r"^(?:谁是|你认识|介绍一下)([\w]{2,16}?)(?:吗|吧|呢)?$")
_RELATION = re.compile(r"^(.{1,16}?)(?:和|跟|与)(.{1,16}?)(?:之间)?(?:是|有)?什么关系(?:啊|呢|吗)?$")
_PERSON_ROLE = re.compile(r"^(.{2,16}?)(?:效力于哪|在哪个车队|是哪个车队|(?:当时)?为什么(?:退赛|参赛|离队))")
_KIN = re.compile(r"^(.{2,16}?)(?:的)?(?:爸爸|妈妈|哥哥|妹妹|父亲|母亲|姐姐|弟弟|队友|对手|队长)(?:是|叫|有)谁")
_DESCRIPTION = re.compile(r"^(?:我|你|他|她|它|这|那|咱|自己|当时|刚才|现在|前车|后车|领跑|领先|上一|第一|世界冠军|车队|车手|对手|冠军|原定|当年|初代|动画|动漫|第.+[集话話]|哪|谁|什么)|的|第.+名")
_NONPERSON = re.compile(r"轮胎|车损|燃油|路况|天气|赛道|策略|车况|引擎|前翼|赛况|油量")
_REAL_SCHUMACHER = re.compile(r"(?:F1|法拉利|迈克尔|米克|现实|一级方程式).*(?:舒马赫|修马赫)|(?:舒马赫|修马赫).*(?:F1|法拉利|现实|一级方程式)", re.I)
_YES = {"是","对","嗯","是的","对的","没错","没错就是她","没错就是他","对就是她","对就是他","就是她","就是他","是她","是他","确认"}
_NO = {"不","不是","不对","错了","不是她","不是他","都不是","不是这个人"}
_NO_IDENTITY = ("その名前では、誰のことか特定できない。", "凭这个名字，我还无法确认你说的是谁。")
_RESTATEMENT = re.compile(r"^(?:我是说|我说的是|我说)")
_PRONOUN_ID = re.compile(r"^(?:那|所以)?(那个人|这个人|他|她)(?:到底|究竟)?(?:是谁|是什么人|是什么身份|是哪位)(?:啊|呢|呀|吗)*$")


def compact(text):
    return _PUNCT.sub("", text)


def name_slots(text):
    cleaned = _PREFIX.sub("", compact(text))
    def looks_like_name(word):
        return bool(word and not _DESCRIPTION.search(word) and not _NONPERSON.search(word)
                    and word not in ("阿斯拉达", "阿斯拉"))
    for pattern in (_RELATION, _KIN, _ID, _REVERSE, _PERSON_ROLE):
        match = pattern.match(cleaned)
        if match:
            return [word for word in match.groups() if looks_like_name(word)]
    return []


def named_in(text):
    return {ALIASES[m.group()] for m in _NAME_PATTERN.finditer(compact(text))}


def real_driver_question(text):
    return bool(_REAL_SCHUMACHER.search(text))


def relationship_pair(question):
    raw = _RESTATEMENT.sub("", compact(question))
    match = _RELATION.match(raw) or _RELATION.match(_PREFIX.sub("", raw))
    if not match:
        if not re.search(r"关系|什么人|是.{0,10}(?:队友|对手|朋友|兄妹|哥哥|妹妹|父亲|母亲|管家)吗|喜欢|暗恋|熟吗", raw):
            return None
        names = {p.name for p in named_in(raw)}
        if re.search(r"跟我|和我|我和|我跟|我是|是我", raw):
            names.add("风见隼人")
        return frozenset(names) if len(names) == 2 else None
    names = []
    for name in match.groups():
        if name in ALIASES:
            names.append(ALIASES[name].name)
        elif name == "我":
            names.append("风见隼人")
        elif name in ("你", "阿斯拉达", "阿斯拉"):
            names.append("阿斯拉达")
        elif name in ("我爸", "我父亲", "我爸爸"):
            names.append("风见广之")
        elif name in ("我妈", "我母亲", "我妈妈"):
            names.append("风见纯子")
        else:
            return None
    return frozenset(names)


@dataclass(frozen=True)
class Pending:
    question: str
    token: str
    proposed: Person | None
    remaining: tuple = ()


@dataclass(frozen=True)
class Decision:
    question: str
    line: tuple | None = None
    pending: Pending | None = None
    status: str = "ordinary"


def ask(pending):
    p = pending.proposed
    line = ((f"{p.japanese}のことか？", f"你说的是{p.name}吗？") if p else
            ("名前をもう一度頼む。", "请再说一遍你问的人名。"))
    return Decision(pending.question, line, pending, "confirm" if p else "repeat")


def nearby(token, sounds):
    if token in OBSERVED:
        return ALIASES[OBSERVED[token]]
    if not 2 <= len(token) <= 16:
        return None
    heard = tuple(sounds.get(ch, ch) for ch in token)
    scores = {}
    for alias, p in ALIASES.items():
        ref = tuple(sounds.get(ch, ch) for ch in alias)
        if heard == ref:
            score = 1.
        elif min(len(ref), len(heard)) >= 2 and max(len(ref), len(heard)) >= 3:
            score = SequenceMatcher(None, heard, ref, autojunk=False).ratio()
        else:
            continue
        if score >= .79:
            scores[p] = max(score, scores.get(p, 0))
    ranked = sorted(scores, key=scores.get, reverse=True)
    if ranked and (len(ranked) == 1 or scores[ranked[0]] - scores[ranked[1]] >= .1):
        return ranked[0]
    return None


def inspect_name(question, token, candidates, sounds, partial):
    # Compare the same position in each hypothesis. A second person in the
    # sentence must never become the proposed correction for the first.
    before, _, after = compact(question).partition(token)
    evidence = set()
    uncertain = partial
    for candidate in candidates[1:]:
        alt = compact(candidate["text"])
        if alt.startswith(before) and alt.endswith(after):
            spelling = alt[len(before):len(alt)-len(after)]
            if spelling in ALIASES:
                evidence.add(ALIASES[spelling])
    confidence = []
    segments = candidates[0].get("segments", []) if candidates else []
    offset = 0
    full = compact(question)
    for segment in segments:
        word = compact(segment["text"])
        start = full.find(word, offset) if word else -1
        if start < 0:
            continue
        offset = start + len(word)
        if offset <= len(before) or start >= len(before) + len(token):
            continue
        if isinstance(segment.get("confidence"), (int, float)):
            confidence.append(segment["confidence"])
        for alternate in segment.get("alternatives", []):
            alt = full[:start] + compact(alternate) + full[offset:]
            if alt.startswith(before) and alt.endswith(after):
                spelling = alt[len(before):len(alt)-len(after)]
                if spelling in ALIASES:
                    evidence.add(ALIASES[spelling])
    if confidence:
        uncertain = min(confidence) < .5
    top = ALIASES.get(token)
    if top:
        if uncertain or evidence - {top} or token in {"舒马赫", "修马赫"}:
            return ask(Pending(question, token, top))
    else:
        proposed = nearby(token, sounds) if not evidence else None
        if not proposed and not evidence and confidence and min(confidence) < .5 and len(token) >= 3:
            same_ending = {p for alias, p in ALIASES.items() if len(alias) == len(token) and alias[1:] == token[1:]}
            if len(same_ending) == 1:
                proposed = next(iter(same_ending))
        if len(evidence) == 1:
            proposed = next(iter(evidence))
        return ask(Pending(question, token, proposed))
    return None


def checked_question(question, candidates=(), sounds=None, partial=False, confirmed=()):
    flat = compact(question)
    confession = re.search(r"(东明乡|东明路乡)表白", flat)
    if confession:
        return ask(Pending(question, confession[1], ALIASES["明日香"]))
    if real_driver_question(flat):
        return Decision(question, _NO_IDENTITY, status="unlisted") if _ID.match(flat) else Decision(question)
    slots = name_slots(flat)
    if not slots:
        # Check names in open-ended questions too, including known mishearings.
        spellings = sorted((*ALIASES, *OBSERVED), key=len, reverse=True)
        slots = [m.group() for m in re.finditer("|".join(map(re.escape, spellings)), flat)]
    unresolved = []
    for token in dict.fromkeys(slots):
        if token not in confirmed:
            decision = inspect_name(question, token, candidates, sounds or {}, partial)
            if decision:
                unresolved.append(decision.pending)
    if unresolved:
        return ask(replace(unresolved[0], remaining=tuple(unresolved[1:])))
    cleaned = _PREFIX.sub("", flat)
    identity = _ID.fullmatch(cleaned) or _REVERSE.fullmatch(cleaned)
    if identity and identity[1] in ALIASES:
        return Decision(question, ALIASES[identity[1]].biography, status="confirmed" if confirmed else "identity")
    return Decision(question, status="confirmed" if confirmed else ("named" if slots else "ordinary"))


def confirm_name(pending, person):
    question = pending.question if pending.token in pending.question else compact(pending.question)
    question = question.replace(pending.token, person.name, 1)
    if pending.remaining:
        current, *rest = pending.remaining
        return ask(replace(current, question=question, remaining=tuple(rest)))
    return checked_question(question, confirmed=(person.name,))


def resolve_person(result, pending=None, previous_question=""):
    raw = result["transcript_text"].strip()
    utterance = compact(raw)
    candidates = result.get("candidates") or []
    if not pending and "驾驶" in raw and "拍得" in raw:
        corrected = raw.replace("拍得", "开得", 1)
        if any(compact(c.get("text", "")) == compact(corrected) for c in candidates[1:]):
            return Decision(corrected, status="candidate")
    sounds = result.get("name_sounds") or {}
    partial = result.get("status") == "recognized_partial"
    prior_names = named_in(previous_question)
    preceding = next(iter(prior_names)) if len(prior_names) == 1 else None
    # Some hypotheses disagree on nearly the entire utterance but share a
    # high-confidence ending such as “关系”. That ending does not identify anyone.
    segments = candidates[0].get("segments", ()) if candidates else ()
    weak_chars = sum(len(compact(s["text"])) for s in segments
                     if 0 < s.get("confidence", 1) < .15 and s.get("alternatives"))
    if (pending or prior_names or "关系" in raw) and weak_chars >= max(2, len(utterance) * .5):
        if preceding and "关系" in raw:
            query = Pending(f"{preceding.name}和对方是什么关系", "对方", None)
            return Decision(raw, (f"{preceding.japanese}と、誰の関係だ？", f"你问的是{preceding.name}和谁的关系？"),
                            query, "repeat")
        return Decision(raw, ("もう一度、聞かせてくれ。", "刚才那句话请再说一遍。"), pending, "unclear")
    restated = _RESTATEMENT.sub("", utterance)
    relation = _RELATION.fullmatch(restated)
    if relation:
        for word in relation.groups():
            if word in {"男的", "女的", "那个男的", "那个女的", "那个人", "他", "她"}:
                # Explicit pronouns can refer back to a single named subject.
                # A garbled description still requires the driver's confirmation.
                other = named_in(restated)
                proposal = preceding if preceding not in other else None
                query = Pending(restated, word, proposal)
                if word in {"他", "她"} and proposal:
                    return confirm_name(query, proposal)
                return ask(query)
    if pending:
        if utterance in _YES:
            alternatives = [compact(c["text"]) for c in candidates[1:]]
            if candidates:
                for segment in candidates[0].get("segments", []):
                    alternatives.extend(compact(word) for word in segment.get("alternatives", []))
            if any(alt in _NO for alt in alternatives):
                return ask(pending)
            return confirm_name(pending, pending.proposed) if pending.proposed else ask(pending)
        if utterance in _NO:
            return ask(replace(pending, proposed=None))
        if utterance in {"算了","取消","不问了"}:
            return Decision(raw, ("了解。", "明白。"), status="cancelled")
        if re.match(r"^(?:那|所以)?(?:他|她|那个人)(?:是谁|是哪个|叫什么|在哪|究竟|到底)", utterance):
            return ask(pending)
        correction = re.sub(r"^(?:不是.*?是|不是|不对是|不对|我说的是|我说|我指的是|对就是|对是|是的就是|就是|是)", "", utterance)
        if correction in ALIASES:
            pick = ALIASES[correction]
            check = inspect_name(raw, correction, candidates, sounds, partial)
            # A deliberate restatement of the proposed name is itself confirmation.
            if check and (pick != pending.proposed or check.pending.proposed != pick):
                return ask(replace(pending, proposed=pick))
            return confirm_name(pending, pick)
        if pending.proposed and named_in(raw) == {pending.proposed}:
            # The speaker may restate the whole question with the corrected
            # name instead of answering the confirmation with a standalone yes.
            _, found, suffix = compact(pending.question).partition(pending.token)
            if found and suffix and utterance.endswith(suffix):
                return checked_question(raw, candidates, sounds, partial, confirmed=(pending.proposed.name,))
        if not name_slots(raw) and re.fullmatch(r"[\u3400-\u9fff]{2,9}", correction) and not re.search(r"谁|什么|怎么|为什么|多少|轮胎|油|车损|继续|讲|比赛|秘鲁|[吗呢]", correction):
            decision = inspect_name(raw, correction, candidates, sounds, partial)
            if not pending.proposed and correction == pending.token and decision and not decision.pending.proposed:
                return Decision(pending.question, _NO_IDENTITY, status="unlisted")
            return ask(replace(pending, proposed=decision.pending.proposed if decision else None))
    pronoun = _PRONOUN_ID.fullmatch(utterance)
    if pronoun:
        antecedents = named_in(previous_question)
        context = Pending(raw, pronoun[1], None)
        if len(antecedents) == 1:
            return confirm_name(context, next(iter(antecedents)))
        return ask(context)
    return checked_question(raw, candidates, sounds, partial)
