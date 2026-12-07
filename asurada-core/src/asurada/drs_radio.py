"""Keep F1's flap position, permission to deploy and equipment fault as separate answers."""
import re

from .response_composer import _front_rival, _rear_rival


_TOPIC = r"(?:drs(?:翼片)?|(?:可动)?(?:尾翼|后翼)(?:翼片)?)"
_PREFIX = re.compile(r"^(?:阿斯拉达)?(?:帮我(?:看|确认)(?:一下)?|告诉我)?(?:现在|目前)?")
_SUBJECT = re.compile(r"^(?P<target>前面那辆车|前面的车|前车|后面那辆车|后面的车|后车|那辆车|对手|他|我们|我|本车)(?:的)?")
_POS = r"(?:打开|开启|开着|开了|开没开|张开|关上|关闭|关了|关着|关没关|收起(?:来)?|合上|收回|展开)"
_SHORT = re.compile(rf"(?:那)?(?:现在)?(?:已经)?{_POS}(?:了)?(?:吗|没|没有|了没)")
_PATTERNS = (
    ("fault", re.compile(rf"{_TOPIC}(?:现在|是不是|是否|有没有)?(?:已)?(?:有故障|故障|坏了|出故障|损坏)(?:了)?(?:吗|没有|没|了吗)?")),
    ("allowed", re.compile(rf"(?:{_TOPIC}(?:现在)?(?:能用|可用|允许开启|允许使用|可以开|能开|能不能开)(?:了吗|吗|了)?|"
                           rf"(?:现在)?(?:能不能|能|可以|能否|允许)(?:打开|开|使用|用){_TOPIC}(?:了吗|吗|了)?|(?:有|有没有){_TOPIC}(?:了吗|吗|了)?)")),
    ("position", re.compile(rf"(?:{_TOPIC}(?:现在|目前)?(?:已经|有没有|是否|是不是)?{_POS}|"
                            rf"(?:已经|有没有|是不是|是否)?(?:开|打开|开启|关|关闭|收起|收回|展开){_TOPIC})(?:了)?(?:吗|没|没有|了没有|了没)?")),
)
_TARGETS = {"own": ("本车", "自車"), "front": ("前车", "前車"), "rear": ("后车", "後続車")}
_WORDS = {
    "position": {
        True: ("DRS 已打开。", "のDRSは開いている。"),
        False: ("DRS 已关闭。", "のDRSは閉じている。"),
        None: ("DRS 翼片位置未知。", "のDRSの開閉状態は不明だ。"),
    },
    "allowed": {
        True: ("获准使用 DRS。", "はDRSの使用が許可されている。"),
        False: ("目前未获准使用 DRS。", "はまだDRSの使用が許可されていない。"),
        None: ("DRS 使用许可未知。", "のDRS使用許可は確認できない。"),
    },
    "fault": {
        True: ("DRS 故障。", "のDRSに故障がある。"),
        False: ("未报告 DRS 故障。", "にDRSの故障報告はない。"),
        None: ("DRS 故障状态未知。", "のDRS故障状態は不明だ。"),
    },
}
_UNSPECIFIED = ("你指前车还是后车？", "前車と後続車のどちらだ？")
_FAULT_BLOCK = ("本车 DRS 故障，不能正常使用。", "自車のDRSには故障があり、正常に使用できない。")


def drs_question(text):
    """Only direct, whole-turn questions about DRS use these instrument readings."""
    text = _PREFIX.sub("", re.sub(r"[\s，。！？、,.!?]+", "", (text or "").lower()))
    subject = _SUBJECT.match(text)
    target = "own"
    if subject:
        word = subject["target"]
        target = ("front" if word.startswith("前") else "rear" if word.startswith("后")
                  else "unspecified" if word in ("那辆车", "对手", "他") else "own")
        text = text[subject.end():]
    text = text.removeprefix("现在").removeprefix("目前")
    for kind, pattern in _PATTERNS:
        if pattern.fullmatch(text):
            return kind, target
    return None


def drs_query_kind(intent):
    kind, target = intent
    if kind == "allowed":
        return {"front":"front_rival_drs_status", "rear":"rear_rival_drs_status"}.get(target, "drs_status")
    return "drs_position" if kind == "position" else "drs_fault_status"


def own_flap_followup(text, context, now_ms):
    """Resolve an omitted subject only for a recent, explicit question about our own DRS."""
    short = _PREFIX.sub("", re.sub(r"[\s，。！？、,.!?]+", "", (text or "").lower()))
    if not _SHORT.fullmatch(short) or context.last_query_kind() not in ("drs_status", "drs_position", "drs_fault_status"):
        return None
    previous = context.snapshot()["last_user_query"]
    if not 0 <= now_ms - previous["timestamp_ms"] <= 15000:
        return None
    last = drs_question(previous["transcript_text"])
    if last and last[1] == "own":
        return "本车DRS" + short.removeprefix("那").removeprefix("现在")
    return None


def _phrase(kind, target, value):
    zh, ja = _TARGETS[target]
    cn, jp = _WORDS[kind][value]
    return zh + (" " if cn.startswith("DRS") else "") + cn, ja + jp


def drs_position_phrases():
    for kind, values in _WORDS.items():
        for target in _TARGETS:
            for value in values:
                yield "drs", *_phrase(kind, target, value)
    yield "drs", *_UNSPECIFIED
    yield "drs", *_FAULT_BLOCK


def drs_words(state, kind, target):
    if target == "unspecified":
        return _UNSPECIFIED
    if target == "own":
        if kind == "allowed" and state.raw.get("drs_fault") is True:
            return _FAULT_BLOCK
        field = {"position":"drs_open", "allowed":"forecast_drs_allowed", "fault":"drs_fault"}[kind]
        value = state.raw.get(field)
    else:
        rival = _front_rival(state) if target == "front" else _rear_rival(state)
        value = None
        if rival is not None:
            index = str(rival.car_index)
            if kind == "allowed":
                entry = (state.raw.get("forecast_rival_resources") or {}).get(index) or {}
                value = entry.get("drs_allowed")
            else:
                field = "rival_drs_open" if kind == "position" else "rival_drs_fault"
                value = (state.raw.get(field) or {}).get(index)
    return _phrase(kind, target, value if type(value) is bool else None)
