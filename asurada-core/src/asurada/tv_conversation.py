"""Match a driver's social turn to a reviewed TV exchange."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import re

from .tv_dialogue import tv_dialogue_line


@dataclass(frozen=True)
class ConversationScene:
    line_id: str
    phrasing: str
    use_driver_cue: bool = False
    stage: int = 0
    playful: bool = False
    finish: str | None = None
    example: str = ""
    gate: str = ""
    prompt: str = ""
    opens: bool = False
    remember_hold: bool = False
    words: str = "anchor"

    @property
    def required_prompt(self):
        return self.prompt


# Each expression covers a complete driver turn. A trailing technical question,
# a negation, or a mention of someone else's car must stay on the normal route.
SCENES = (
    ConversationScene("tv01-087485", r"你(?:到底|究竟)?是谁[啊呀]?|"
                      r"你(?:叫|的名字叫?)什么(?:名字)?[呀啊]?|介绍一下你自己"),
    ConversationScene("tv03-115374", r"(?:刚才)?(?:谢谢|多谢)(?:你)?(?:啦|了)?|(?:刚才)?谢了|"
                      r"(?:刚才)?多亏(?:有)?你(?:了)?", True),
    ConversationScene("tv16-091186", r"你(?:可真|还真|确实|真)(?:出色|厉害|了不起|体贴)(?:啊|呀)?|"
                      r"(?:干得漂亮|真有你的|真有两下子)", stage=2, playful=True),
    ConversationScene("tv36-130957", r"(?:来吧)?(?:咱们|我们)(?:一起)?(?:去|来)?(?:拿|夺)(?:下|个)?冠军(?:吧)?", True),
    ConversationScene("tv37-101115", r"(?:这场|这次|这)?(?:是)?(?:咱们|我们)(?:俩|两个)?(?:一起)?赢的",
                      True, finish="won"),
    ConversationScene("tv37-101987", r"谢谢(?:你)?(?:这感觉|感觉)(?:太棒了|真好)", True, finish="finished"),
)


# The first phrasing is a normal microphone utterance. Extra alternatives are
# full-turn matches as well, so an appended telemetry question keeps its route.
def _scene(line_id, example, alternatives="", *, cue=False, **kwargs):
    phrasing = re.escape(_utterance(example))
    if alternatives:
        phrasing += "|" + alternatives
    return ConversationScene("tv" + line_id, phrasing, use_driver_cue=cue, example=example, **kwargs)


def _utterance(text: str) -> str:
    spoken = re.sub(r"[\s，。！？、,.!?]+", "", text)
    return spoken.removeprefix("阿斯拉达").removesuffix("阿斯拉达")


CHAMPIONSHIP = "tv30-086188"
GOAL_SCENE = ConversationScene(CHAMPIONSHIP, "", opens=True, words="no_name")
REASON = "tv35-109686"
ENDURANCE = "tv37-071367"
SOCIAL_SCENES = (
    _scene("01-088712", "又跑出去了。你说实话，我开得怎么样？", "我又跑宽了你说实话我开得怎么样", gate="repeated_offtrack"),
    _scene("01-099191", "有这种功能，你早点告诉我啊。", "你怎么现在才告诉我", cue=True, gate="report"),
    _scene("02-061053", "我该怎么办？", "我该怎么选|我现在该怎么选", cue=True, words="next", opens=True),
    _scene("03-109702", "帮我调一下。", "帮我弄一下|替我改一下|你来调整一下"),
    _scene("04-075443", "还好你提醒了我。", "刚才多亏你提醒我|幸好你刚才提醒了我", gate="warning"),
    _scene("05-024809", "告诉我车子的状况。", "汇报一下整车损伤情况|我们到了就要马上开始整备告诉我车子的状况", gate="car_ok", words="car_report"),
    _scene("05-038845", "如果我也这样跑，就能更快吗？", "照你说的跑有可能更快吗", cue=True, gate="coaching"),
    _scene("09-076323", "下个刹车点，帮我盯紧点。", "继续帮我盯紧那个刹车点", gate="brake"),
    _scene("09-118145", "该刹的时候叫我。", "刹车的时机由你告诉我|该刹车了就告诉我", gate="brake"),
    _scene("09-124165", "得抓紧。我加速了，阿斯拉达。", "我开始加速了|我加速了", cue=True, gate="green"),
    _scene("16-087313", "赛车现在还能行驶吗？", "车现在还能走吗|车子现在还跑得动吗", gate="running", words="first"),
    _scene("34-105268", "这段我听你报挡。", "准备好了我听你报[挡档]位", gate="gears"),
    _scene("05-037443", "你是说，我这次刹早了？", "也就是说我这圈比平时早踩了刹车", gate="earlier_braking"),
    _scene("18-060287", "入弯报挡就拜托你了。", "入弯[挡档]位提醒就拜托你了", gate="gears"),
    _scene("21-075686", "我们要追上去，阿斯拉达。", "我们去追前面那辆车|我们要追上去", cue=True, gate="ahead"),
    _scene("26-047523", "刚才的黄旗，你怎么没提醒我？", "刚才有黄旗你怎么没说|刚才那面黄旗你提醒过我吗", gate="yellow_warning"),
    _scene("36-130957", "当然想，我想拿冠军。", "想|当然想|我要争冠|我想拿冠军|继续追|追领先车|继续往前追", prompt=CHAMPIONSHIP),
    _scene("21-097213", "先保住现在的位置。", "我要先保住位置|先保名次", prompt=CHAMPIONSHIP, remember_hold=True),
    _scene("35-109686", "我不想争冠了。", "不想|我不想", prompt=CHAMPIONSHIP, opens=True),
    _scene("33-073290", "刚才那下超过去，真过瘾。", "刚才那次超车真过瘾|刚才那个超车真让我激动", gate="recent_overtake", opens=True),
    _scene("21-097213", "先保住现在的位置。", "我要先保住位置|先保名次", prompt="tv02-061053", remember_hold=True),
    _scene("24-043616", "我刚才说的是先保位置，对吧？", "我刚才说的是保名次对吧", gate="hold_memory"),
    _scene("21-097213", "我想把这套胎留到终点，先保住位置。", "前车太快了先保住位置|我要先保住位置|先保名次",
           prompt=REASON, remember_hold=True),
    _scene("21-097213", "我不想解释，到这里吧。", "不想说了别再问了|我不想说原因", prompt=REASON),
    _scene("37-071367", "我很累，但还想接着跑。", "我有点撑不住了但还想继续比赛", opens=True, words="no_name"),
    _scene("37-086253", "我会做到。我相信这辆车，也相信你。", "我相信这台车也相信你|我们一起挑战自己的极限", prompt=CHAMPIONSHIP, words="preceding_ack"),
    _scene("33-114915", "用不着你操心。", "这件事不用你操心", prompt="tv33-073290"),
    _scene("36-075473", "撑不住了，我先歇会儿。", "我先休息不跑了|先休息", prompt=ENDURANCE),
    _scene("36-075473", "我一定撑得住。阿斯拉达，只要你和我一起。", "我能撑住我自己决定", prompt=ENDURANCE),
)

SCENES += SOCIAL_SCENES


@lru_cache(maxsize=None)
def scene_words(scene):
    line = tv_dialogue_line(scene.line_id)
    if scene.words == "first":
        return line.chinese.partition("。")[0] + "。", line.japanese.partition("。")[0] + "。"
    if scene.words == "car_report":
        report = tv_dialogue_line("tv02-123043")
        return line.chinese + report.chinese, line.japanese + report.japanese
    if scene.words == "preceding_ack":
        acknowledgement = line.turns[-2]
        assert acknowledgement.speaker == "阿斯拉达"
        return acknowledgement.chinese + line.chinese, acknowledgement.japanese + line.japanese
    if scene.words == "next":
        index = next(i for i, turn in enumerate(line.turns) if turn.start_ms == line.start_ms)
        turns = line.turns[index:index + 2]
        assert len(turns) == 2 and all(t.speaker == "阿斯拉达" for t in turns)
        return "".join(t.chinese for t in turns), "".join(t.japanese for t in turns)
    if scene.words == "no_name":
        return line.chinese.replace("隼斗，", ""), line.japanese.replace("ハヤト、", "")
    return line.chinese, line.japanese


def scene_metadata(scene):
    line = tv_dialogue_line(scene.line_id)
    zh, ja = scene_words(scene)
    use = {"next": "context", "preceding_ack": "context", "car_report": "adapted"}.get(
        scene.words, "exact" if scene.words == "anchor" else "excerpt")
    start = line.start_ms
    if scene.words == "preceding_ack":
        start = line.turns[-2].start_ms
    data = {"tv_dialogue_id": line.line_id, "tv_dialogue_use": use,
            "tv_dialogue_turn_start_ms": start, "tv_dialogue_zh": zh, "tv_dialogue_ja": ja}
    if scene.words == "car_report":
        data["tv_dialogue_additional_ids"] = ["tv02-123043"]
    return data


def conversation_phrases():
    for scene in (*SCENES, GOAL_SCENE):
        zh, ja = scene_words(scene)
        yield scene.line_id, zh, ja


def conversation_line_ids() -> tuple[str, ...]:
    return tuple(dict.fromkeys(scene.line_id for scene in (*SCENES, GOAL_SCENE)))


@lru_cache(maxsize=1)
def _driver_cues() -> dict[str, ConversationScene]:
    cues = {}
    for scene in SCENES:
        if not scene.use_driver_cue:
            continue
        line = tv_dialogue_line(scene.line_id)
        if line.needs_review:
            continue
        previous = next((turn for turn in reversed(line.turns) if turn.end_ms <= line.start_ms), None)
        if previous is not None and previous.speaker == "风见隼斗":
            cues[_utterance(previous.chinese)] = scene
    return cues


def conversation_scene(text: str | None, pending: str | None = None) -> ConversationScene | None:
    if not text or len(text) > 160:
        return None
    spoken = _utterance(text)
    if pending:
        for scene in SCENES:
            if scene.required_prompt == pending and re.fullmatch(scene.phrasing, spoken):
                return scene
    cue = _driver_cues().get(spoken)
    if cue is not None:
        return cue
    return next((scene for scene in SCENES if re.fullmatch(scene.phrasing, spoken)), None)
