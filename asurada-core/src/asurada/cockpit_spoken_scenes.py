"""First-person TV memories, drawn from the reviewed speaker's actual dialogue."""
import re
from functools import lru_cache

from .cockpit_people import named_in
from .tv_dialogue import tv_dialogue_line


_ANCHORS = {
    "germany": re.compile(r"(?:德国|大友|让二).{0,22}(?:争执|争吵|吵架|吵了|减速|怪你|埋怨你|怀疑你|不信任你|责怪你)|(?:争执|和你吵|怪你|埋怨你|责怪你).{0,14}(?:德国|大友)"),
    "peru": re.compile(r"(?:秘鲁|[莉丽]塔|生日歌).{0,20}(?:学(?:会|了|唱)?(?:那首|这首|生日)?歌|学唱|教你|音阶|歌.{0,4}礼物)|教你(?:学)?唱.{0,8}(?:生日歌|那首歌)|(?:学歌|教你唱歌).{0,12}(?:秘鲁|[莉丽]塔)"),
    "transfer": re.compile(r"(?:拒绝|不(?:肯|能|愿意|愿)|不能服从).{0,10}(?:换车|换.{0,3}车[体身]|移植|转移到新车|搬到新车)|(?:换车[体身]?|移植|新车[体身]?).{0,12}(?:拒绝|不肯|不愿意|不愿|不答应)"),
}
_FOLLOWUP = re.compile(r"^(?:那|这|么|可|所以|不过|当时|那时|后来|你|自己|心里|是|又|到底|究竟)*"
                       r"(?:(?:那么|这么|那样|这样)做是为什么|怎么想|怎么觉得|怎么看(?:这件事)?|什么想法|觉得呢|的想法呢|为什么(?:这么|那么|这样|那样)做|"
                       r"为什么|为何|怎么回事|什么原因|发生了什么|做了什么|说了什么|有何感想|怎么会这样)"
                       r"(?:的|了|事|呢|啊|呀|吗)*$")
_DETAILS = {
    "germany": r"减速指令|叫我减速|[我你].{0,5}(?:难过|伤心|悲伤)|避开.{0,4}接触|赛后.{0,10}(?:怪你|责怪|事故)|赛车生涯",
    "peru": r"生日歌|那些音阶|这首歌|那首歌|记下(?:它|来)|学过一次|歌.{0,6}礼物",
    "transfer": r"保护系统|你的回路|这副车身|那个命令|转移系统|怕.{0,3}(?:被换掉|消失|死)|舍不得.{0,3}车",
}
_NEW_TOPIC = re.compile(r"^(?:现在|换个话题)|爸爸|父亲|妈妈|母亲|是谁|什么关系|哪一?[集话話]|第几[集话話]|(?:你觉得|你怎么看).{0,8}(?:天气|轮胎|赛道|燃油)")
_SUGGESTED_MOTIVE = re.compile(r"(?:因为|其实|是不是|难道|难不成|害怕|怕自己).{0,12}(?:舍不得|怕死|害怕|嫉妒|报复|恨我|讨厌我|故意害|被抛弃|孤独|死去|消失)")


def spoken_scene(text, previous):
    for key, pattern in _ANCHORS.items():
        if pattern.search(text):
            return key
    last = next((item[1] for item in previous if isinstance(item, tuple) and item[0] == "spoken_scene"), None)
    if last and not (_NEW_TOPIC.search(text) or named_in(text)):
        if _FOLLOWUP.search(text) or re.search(_DETAILS[last], text) or _SUGGESTED_MOTIVE.search(text):
            return last
    return None


def quote(card, *, at_ms=None, sentences=None):
    line = tv_dialogue_line(card)
    if line.needs_review:
        raise ValueError(f"Unreviewed cockpit dialogue: {card}")
    turn = line if at_ms is None else next(t for t in line.turns if t.start_ms == at_ms)
    if turn.speaker != "阿斯拉达":
        raise ValueError(f"Wrong cockpit speaker: {card}")
    if sentences is not None:
        def excerpt(text):
            return "".join(re.findall(r"[^。！？!?]+[。！？!?]", text)[sentences])
        return excerpt(turn.japanese), excerpt(turn.chinese)
    return turn.japanese, turn.chinese


def recollection(line, lead_ja, lead_zh, *, question=False):
    # The lead reports Hayato's preceding line on the same dialogue card.
    ja, zh = line
    verb_ja, verb_zh = ("聞いた", "问你") if question else ("答えた", "回答")
    return (f"{lead_ja}私は「{ja.rstrip('。')}」と{verb_ja}。",
            f"{lead_zh}我{verb_zh}：「{zh}」")


@lru_cache(maxsize=3)
def scene_evidence(scene):
    # The labels tell the model who spoke and which action the line explains.
    # Only reviewed Japanese and its paired subtitle can reach the dashboard.
    if scene == "germany":
        return (
            ("event", "你质问我叫你减速是否导致和大友接触。我当时回答碰撞避不开。", recollection(
                quote("tv34-090050", at_ms=897880), "君は、私が減速を指示しなければ大友との接触を避けられたと言った。",
                "你说，要是我没叫你减速，你本来可以避开大友的车。")),
            ("view", "争执时我仍坚持自己的判断。", quote("tv34-090637", sentences=slice(0, 1))),
            ("view", "我坚持自己的判断，并提醒你别再相信监视器。", quote("tv34-090637")),
            ("reason", "你问我为什么发出那个驾驶指令。我说它是为了你的安全。", quote("tv34-090050")),
            ("blame", "我先问你原因，你接着说因为我，大友的赛车生涯……我回答无法理解。", recollection(
                quote("tv35-109686", at_ms=1103490), "君が大友のレーサー生命のことを持ち出し、私を責めた時、",
                "你提到大友的赛车生涯，责怪我时，")),
            ("sorrow", "事故后看到你难过，我亲口对你说的感受。", quote("tv35-112489", sentences=slice(-2, None))),
            ("sorrow_reason", "如果你问的正是我为什么也会难过，我当时也问过自己。", quote("tv35-112489", sentences=slice(0, 2))),
        )
    if scene == "peru":
        return (
            ("event", "你把生日歌当礼物，我当时反问了一句。", recollection(
                quote("tv16-042701"), "君が誕生日に歌を贈ると言った時、", "你说要把歌当作生日礼物送给她时，", question=True)),
            ("view", "听你介绍这份礼物时，我对音乐和礼物的想法。", quote("tv16-041651")),
            ("reason", "想给莉塔勇气是你说的。我对记下这件事的解释只到这句为止。", quote("tv16-043776")),
            ("recall", "后来你问起我怎么还记得、怎么还会唱。", quote("tv16-090966")),
        )
    if scene == "transfer":
        return (
            ("backup", "有人要求备份，我当场拒绝命令。", quote("tv24-039475")),
            ("event", "你说要把我移到新车上，我当时的回答。", recollection(
                quote("tv24-040640"), "君が私を新しいマシンに移したいと言った時、", "你说想把我移到新车上时，")),
            ("condition", "当时车身与回路的实际状态。", quote("tv24-041567")),
            ("view", "我其实也想照你说的做，只凭自己的意志却办不到。", quote("tv24-049163")),
            ("view", "当时我如何看待守护现有系统这件事。", quote("tv24-045000")),
            ("reason", "我的使命和拒绝换车的理由。", quote("tv24-042186")),
            ("reason", "具体是什么机制阻止移植。", quote("tv24-051050")),
        )
    raise KeyError(scene)


def evidence_for_question(scene, text):
    if _SUGGESTED_MOTIVE.search(text):
        return (), True
    aspects = (
        ("sorrow_reason", r"(?:为什么|为何).{0,8}(?:难过|伤心|悲伤)|(?:难过|伤心|悲伤).{0,5}(?:为什么|什么原因)"),
        ("sorrow", r"难过|伤心|悲伤"),
        ("blame", r"赛车生涯|赛后.{0,10}(?:怪你|责怪|事故)|(?:怪你|责怪你).{0,8}(?:赛后|断送)"),
        ("recall", r"还记得|没忘|没忘记|学过一次|还会唱"),
        ("condition", r"回路|车身.{0,4}(?:损坏|状态)"),
        ("backup", r"备份"),
        ("reason", r"为什么|为何|为啥|什么原因|理由|保护系统"),
        ("view", r"怎么想|怎么看|觉得|想法|想过什么"),
        ("event", r"发生了什么|出了什么事|怎么回事|做了什么|说了什么"),
    )
    choices = scene_evidence(scene)
    for aspect, pattern in aspects:
        if re.search(pattern, text):
            matched = [(label, line) for tag, label, line in choices if tag == aspect]
            if matched:
                # Only a direct request for the recorded event, view or reason
                # is known to have an answer. Other premises can be unsupported.
                direct = _FOLLOWUP.fullmatch(text) or re.search(r"(?:当时|争执时|那时)(?:到底)?发生了什么(?:事)?$", text)
                return matched, not direct
    return [(label, line) for _, label, line in choices], True
