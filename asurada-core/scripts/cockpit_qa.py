"""Run one dashboard conversation under the macOS voice app's permissions."""
import json
import math
import os
import queue
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import wave
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from urllib.request import Request, urlopen

from cockpit_capture import WAKE_NAMES, Panel, capture, output_device, speech_end
from asurada.cockpit_audio import HELPER as OUTPUT_HELPER, RadioInterrupted, headset_stream
from asurada.radio_recall import recall_readings
from asurada.decode import decode_snapshot
from asurada.response_composer import assess_domain
from asurada.interaction import build_snapshot_query_input_event
from asurada.live_speech import live_speech_client
from asurada.published_session import PublishedSessionProbe
from asurada.race_voice_catalog import DRIVER_READINGS, corner_assist_phrases, key
from asurada.personality_voice_worker import valid_voice_file
from asurada.semantic_normalizer import corner_gear_command
from asurada.tyre_forecast import wear_forecast
from asurada.tv_race_queries import race_position
from asurada.wheel_telemetry import tyre_damage_report, tyre_damage_values, tyre_wear_report
from asurada.wing_damage import wing_values
from asurada.attack_opportunity import front_target
from asurada.speech_service import read_message
from asurada.cockpit_background import narrative_context, standing_background
from asurada.cockpit_persona import (
    BASE_PERSONA, OUTPUT_STYLE, profile_prompt, read_profile,
    recall_lines, recall_topics,
)
from asurada.cockpit_tv_world import world_context
from asurada.cockpit_people import Decision, name_slots, named_in, resolve_person
from asurada.race_voice_render import synthesize

MODEL = "qwen3:8b"
CONTEXT_SIZE = 12288
REPLY_TOKENS = 180
NO_RACE_DATA = "現在のレースデータは届いていない。"
LIVE_POSITION = re.compile(r"(?:今天|这场|本场|这圈|刚才|游戏[里中]|实赛|当前|现在).{0,16}"
                           r"(?:倒数|垫底|名次|排名|排第|落后|第[一二两三四五六七八九十零〇\d]{1,3}[名位]|[冠亚季]军)")
POSITION_QUERY = re.compile(
    r"(?:请|帮我|告诉我)?(?:这场比赛|本场比赛|目前|现在|当前)?(?:我(?:目前|现在|当前)?)?"
    r"(?:的)?(?:是|排在|在)?(?:排名|名次|排?第几(?:名|位)?)"
    r"(?:怎么样|是多少|如何|多少|是第几(?:名|位)?|了|啊|呢|吗)?"
)
RIVAL_QUERY = re.compile(
    r"(?:请|帮我|告诉我|查一下|报一下)?(?:现在|目前|当前|这场比赛)?"
    r"(?:我(?:的|离|跟|和|与)?|离|跟|和|与|距离)?(?:现在|目前)?"
    r"(?P<target>前后(?:车|两辆车)|前车和后车|前车|后车|前面|后面|前方|后方|领先我|落后我)"
    r"(?:的(?:那辆)?车|的(?:是)?|那辆车|那台车)?(?:现在)?"
    r"(?P<detail>.*)"
)
RIVAL_DETAIL = re.compile(
    r"(?:都)?(?:是)?(?:谁(?:的车)?|哪位车手|哪个(?:人|车手)|哪辆车|叫什么(?:名字)?)(?:啊|呢)?"
    r"|(?:是不是|不是|是)[\w· -]{1,24}(?:吗|吧)"
    r"|(?:离|跟|和|与)?(?:我|我有)?(?:还|有)?(?:差(?:距|了)?(?:是)?|落后|领先)?"
    r"(?:几秒|多少秒?|有多远|多远|多近)(?:了|呢|啊)?"
    r"|(?:的)?(?:车手|对手|名字|时差|差距)(?:呢|是多少|是多少秒)?|呢|"
)
RIVAL_FOLLOWUP = re.compile(r"(?:那|所以)?(?:他|这辆车|那辆车)?"
                            r"(?:是谁(?:的车)?|哪位车手|谁的车|差(?:了)?(?:几秒|多少秒)|差距是多少)(?:呢|啊)?")
CHAT = "http://127.0.0.1:11434/api/chat"
VOICE = Path.home() / ".asurada/voice/race-current"
def calling_asurada(text):
    name, question = WAKE_NAMES.preview_match(text)
    return bool(name and not question)


def now_ms():
    return time.time_ns() // 1_000_000


BILINGUAL = {"type": "object", "properties": {"ja": {"type": "string"}, "zh": {"type": "string"}},
             "required": ["ja", "zh"], "additionalProperties": False}


def chat(messages, stream, lines=None, *, compact=False):
    body = {"model": MODEL, "messages": messages, "think": False, "stream": stream,
            "keep_alive": "10m", "options": {"num_ctx": 3072 if compact else CONTEXT_SIZE, "num_predict": 108 if compact else REPLY_TOKENS,
                                           "temperature": 0.23}}
    if stream:
        if lines:
            body["format"] = {**BILINGUAL, "properties": {"ja": {"type": "string", "enum": list(lines)},
                                                          "zh": {"type": "string", "enum": list(lines.values())}}}
        else:
            body["format"] = BILINGUAL
    req = Request(CHAT, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    return urlopen(req, timeout=30 if stream else 180)


def retained_history(history, profile, budget):
    """Reserve space for the standing background and keep complete, permitted exchanges."""
    kept = []
    for exchange, previous, _, _ in reversed(history[-12:]):
        if previous is not None and previous != profile:
            continue
        cost = sum(len(message["content"].encode("utf-8")) + 16 for message in exchange)
        if cost > budget:
            break
        kept.append(exchange)
        budget -= cost
    return [message for exchange in reversed(kept) for message in exchange]


_RACE_CHAT = re.compile(
    r"遥测|电台|车损|受损|油量|圈速|还剩.*圈|轮胎|时差|排第|名次|前[翼车]|"
    r"后[翼车]|刹车|刹点|进站|档位|挡位|部署|里程|比赛情况|开得怎样|开得怎么样|\b(?:ERS|DRS)\b", re.I)
_COMPACT_CHAT_STYLE = (
    "君はナビシステムのアスラーダ。自称は「私」、相手は目の前のハヤト。"
    "今の問いに、直前の話を踏まえて短い常体の一文で答える。訂正されたら受け入れて話を進める。"
    "今回の雑談には走行データを使わない。走行中だと決めつけたり、過去の出来事を作ったりしない。"
    "JSONは最初に短い日本語のja、次に同じ意味・視点の中国語のzh。中文写隼人。"
)


def compact_chat_messages(question, history, profile):
    return [{"role": "system", "content": _COMPACT_CHAT_STYLE},
            *retained_history(history[-4:], profile, 5000), {"role": "user", "content": question}]


def race_facts(feed):
    try:
        data = json.loads(feed.read_bytes())
        if 0 <= now_ms() - data["source_timestamp_ms"] <= 2500:
            return json.dumps({k: data[k] for k in ("session", "car", "tyres", "gaps", "damage") if k in data},
                              ensure_ascii=False, allow_nan=False)
    except (OSError, KeyError, ValueError, TypeError):
        pass
    return NO_RACE_DATA


def string_field(raw, name):
    # Decode only complete escape sequences. A streamed JSON string can end mid-escape.
    match = re.search(r'"' + name + r'"\s*:\s*"((?:[^"\\]|\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4}))*)("?)', raw)
    if not match:
        return "", False
    return json.loads('"' + match[1] + '"'), bool(match[2])


_JA_ACK = re.compile(r"^(?:はい|うん|ええ)[。！!、，,]\s*")
_ZH_ACK = re.compile(r"^(?:嗯|嗯嗯|是的|好的)[。，、！!,]\s*")


def without_leading_ack(text, closed, pattern):
    match = pattern.match(text)
    if not match:
        return text
    remainder = text[match.end():]
    # A standalone yes can be the whole answer. Wait for more text before deciding.
    return text if closed and not remainder else remainder


class RepeatedReply(Exception):
    pass


def generate_reply(messages, phrases, publish_translation, cancelled, lines, compact=False, japanese_ready=None,
                   overlap_subtitles=False):
    previous = [m["content"] for m in messages if m["role"] == "assistant"][-4:]
    repeat_request = re.search(r"再(?:说|播|念|重复)一遍|再说一次|重复一[遍次]", messages[-1]["content"])
    avoid = () if lines or repeat_request else tuple(previous)
    try:
        for attempt in range(2):
            try:
                stream_reply(messages, phrases, publish_translation, cancelled, lines, avoid, compact=compact,
                             japanese_ready=japanese_ready, overlap_subtitles=overlap_subtitles)
                break
            except RepeatedReply:
                if attempt:
                    recovery = (
                        ("今の話に戻ろう、ハヤト。私のどの言葉が気になった？", "隼人，回到你刚才说的。你在意的是我哪句话？"),
                        ("今度は私から聞こう。今日、いちばん気持ちよく走れたのはどのコーナーだ？", "这次我来问你。今天哪个弯让你开得最痛快？"),
                        ("君の言い分も聞こう。どの言葉が気になった？", "我也听听你的想法。你在意的是哪句话？"),
                    )
                    change = re.search(r"换一?个|换个话题|说别的", messages[-1]["content"])
                    options = recovery[1:] + recovery[:1] if change else recovery
                    ja, zh = next((item for item in options if item[0] not in avoid),
                                  next(item for item in options if item[0] != avoid[-1]))
                    phrases.put(ja)
                    publish_translation(zh)
                    break
                # Keep the immediately preceding exchange for references, but
                # discard the longer loop that just caused a duplicate.
                tail = messages[-3:] if len(messages) >= 4 else messages[1:]
                messages = [messages[0], *tail]
    except Exception as error:
        phrases.put(error)
    finally:
        phrases.put(None)


def stream_reply(messages, phrases, publish_translation, cancelled, lines, avoid, *, compact=False, japanese_ready=None,
                 overlap_subtitles=False):
    raw = ""
    emitted = 0
    chinese = ""
    complete_phrases = []
    recorded_japanese = False
    with (chat(messages, True, lines, compact=True) if compact else chat(messages, True, lines)) as response:
        for line in response:
            if cancelled.is_set():
                return
            event = json.loads(line)
            if event.get("error"):
                raise RuntimeError("8B 返回了错误。")
            raw += event.get("message", {}).get("content", "")
            japanese, closed = string_field(raw, "ja")
            if not lines:
                japanese = without_leading_ack(japanese, closed, _JA_ACK)
            if japanese and any(prior.startswith(japanese) for prior in avoid):
                if not closed:
                    continue
                if japanese in avoid:
                    raise RepeatedReply
            if lines and not any(candidate.startswith(japanese) for candidate in lines):
                raise RuntimeError("8B 的历史回答与可核实记录不符。")
            while emitted < len(japanese) and (not lines or (closed and japanese in lines)):
                tail = japanese[emitted:]
                boundary = re.search(r'[。！？!?]+[」』”]*', tail)
                if not boundary and not closed:
                    break
                length = boundary.end() if boundary else len(tail)
                emitted += length
                part = tail[:length].strip()
                if any(char.isalnum() for char in part):
                    complete_phrases.append(part)
            if closed and complete_phrases and not recorded_japanese:
                recorded_japanese = True
                if japanese_ready is not None:
                    japanese_ready()
                if overlap_subtitles:
                    phrases.put("".join(complete_phrases))
            translation, zh_closed = string_field(raw, "zh")
            translation = without_leading_ack(translation, zh_closed, _ZH_ACK)
            if lines:
                translation = lines.get(japanese, "") if closed else ""
            elif "ナイト・シューマッハ" in japanese:
                translation = re.sub(r"[奈纳]特[·・\s]?舒马赫", "奈特·舒马赫", translation)
            if translation != chinese and (zh_closed or not compact):
                chinese = translation
                publish_translation(chinese)
            if event.get("done"):
                result = json.loads(raw)
                if not result["ja"].strip() or not result["zh"].strip():
                    raise RuntimeError("8B 没有给出完整的日语回答和中文字幕。")
                # Open replies can stall between model sentences. Validate the
                # text first; the player still opens after only the first PCM sentence.
                if overlap_subtitles and recorded_japanese:
                    return
                if compact:
                    phrases.put("".join(complete_phrases))
                else:
                    for part in complete_phrases:
                        phrases.put(part)
                return
    raise RuntimeError("8B 的回答在传输中断开。")


class Reply:
    def __init__(self, messages=None, lines=None, *, spoken=None, compact=False, overlap_subtitles=None):
        self.phrases = queue.Queue()
        self.cancelled = threading.Event()
        self.panel = None
        self.chinese = ""
        self.lock = threading.Lock()
        self.fixed = bool(spoken)
        self.compact = compact
        enabled = os.getenv("ASURADA_OVERLAP_SUBTITLES") == "1" if overlap_subtitles is None else overlap_subtitles
        self.overlap_subtitles = bool(enabled and compact and not lines and not spoken)
        self.japanese_ready_ms = None
        self.subtitle_ready_ms = None
        if spoken:
            ja, self.chinese = spoken
            self.phrases.put(ja)
            self.phrases.put(None)
            return
        threading.Thread(target=generate_reply,
                         args=(messages, self.phrases, self.translate, self.cancelled, lines, compact,
                               self.record_japanese_ready, self.overlap_subtitles), daemon=True).start()

    def record_japanese_ready(self):
        self.japanese_ready_ms = now_ms()

    def translate(self, text):
        with self.lock:
            if self.cancelled.is_set():
                return
            self.chinese = text
            if self.compact:
                self.subtitle_ready_ms = now_ms()
            if self.panel is not None:
                self.panel.update(fields={"answer_zh": text})

    def confirm(self, panel):
        with self.lock:
            self.panel = panel
            if self.chinese:
                panel.update(fields={"answer_zh": self.chinese})


def headset_samples(pcm):
    """Bring quiet dialogue up 6 dB with a smooth knee below the existing output ceiling."""
    import numpy as np
    x = np.frombuffer(pcm, "<i2").astype(np.float32) * (.64 / 32768)
    loud = np.abs(x) > .24
    if loud.any():
        excess = (np.abs(x[loud]) - .24) / .08
        x[loud] = np.sign(x[loud]) * (.24 + .08 * np.tanh(excess))
    return x


def play_reply(panel, reply, voice_dir, resident, client, context, device, rate, end, *, before_audio=None):
    import numpy as np
    stream = control = reader = None
    completed = {}
    ended = threading.Event()
    meter = panel.path.with_name("meter.json")

    def read_device():
        try:
            with stream.makefile("rb") as events:
                for line in events:
                    event = json.loads(line)
                    if "meter_ms" in event:
                        data = {"playback_active": True, "updated_at_ms": event["meter_ms"],
                                "amplitude_level": event["level"], "amplitude_bands": event["bands"]}
                        temp = meter.with_suffix(".new")
                        temp.write_text(json.dumps(data))
                        temp.replace(meter)
                    elif "sent_frames" in event:
                        completed.update(event)
                    else:
                        first = event["first_presentation_ms"]
                        fields = {"first_ms": first}
                        if end is not None and first >= end:
                            fields["latency_ms"] = round(first - end)
                        panel.update("speaking", fields=fields)
        except (BrokenPipeError, ConnectionResetError):
            pass  # The radio owner closed the PCM channel. Its control receipt gives the cause.
        finally:
            meter.unlink(missing_ok=True)
            ended.set()

    def finish():
        result = read_message(control, deadline=time.monotonic() + 3)
        if result.get("outcome") == "interrupted":
            raise RadioInterrupted(result.get("reason"))
        if result.get("outcome") != "complete":
            raise RuntimeError("音频输出发生变化，问答已停止。")

    with ExitStack() as resources:
        def send_audio(text):
            if reply.fixed:
                cached = VOICE / "ja" / (key(text) + ".wav")
                if valid_voice_file(cached, text):
                    with wave.open(str(cached), "rb") as audio:
                        publish(audio.readframes(audio.getnframes()), audio.getframerate())
                    return
            chunks = []
            asset = uuid.uuid4().hex + uuid.uuid4().hex
            started = time.monotonic()
            ready = None
            source_rate = None
            buffered_frames = 0
            released = False

            def collect(pcm, pcm_rate):
                nonlocal ready, source_rate, buffered_frames, released
                if source_rate is not None and source_rate != pcm_rate:
                    raise RuntimeError("日语回答的采样率不一致。")
                source_rate = pcm_rate
                now = time.monotonic()
                if ready is None:
                    ready = now
                    panel.update(fields={"tts_first_chunk_ms": now_ms()})
                if released:
                    publish(pcm, pcm_rate)
                    return
                chunks.append(pcm)
                buffered_frames += len(pcm) // 2
                # Include the initial decoder cost before letting an unsteady
                # producer open the player. Short or slow answers stay buffered.
                buffered_s = buffered_frames / pcm_rate
                if (reply.compact and len(chunks) >= 3 and buffered_s >= 1.4
                        and buffered_s >= 1.6 * (now - started)):
                    publish(b"".join(chunks), pcm_rate)
                    chunks.clear()
                    released = True

            try:
                with redirect_stdout(sys.stderr):
                    synthesize(voice_dir, "ja", [(asset, text)], resident=resident,
                               publish_chunk=collect,
                               streaming_interval=0.48 if reply.compact else 0.24)
            finally:
                for suffix in (".wav", ".lock"):
                    (voice_dir / "ja" / (asset + suffix)).unlink(missing_ok=True)
            if source_rate is None:
                raise RuntimeError("日语回答未生成可播放的音频。")
            panel.update(fields={"tts_render_done_ms": now_ms(), "tts_early_playback": released})
            if chunks:
                publish(b"".join(chunks), source_rate)

        def publish(pcm, source_rate):
            nonlocal stream, control, reader
            if ended.is_set():
                finish()
                raise RuntimeError("问答语音流提前结束。")
            if stream is None:
                panel.update(fields={"pcm_ms": now_ms()})
                stream, control = resources.enter_context(headset_stream(client, device, rate, context))
                if before_audio is not None and not before_audio():
                    raise RadioInterrupted("cockpit_attack_window_expired")
                reader = threading.Thread(target=read_device, daemon=True)
                reader.start()
            audio = headset_samples(pcm)
            if source_rate != rate:
                positions = np.arange(round(len(audio) * rate / source_rate)) * source_rate / rate
                audio = np.interp(positions, np.arange(len(audio)), audio)
            try:
                stream.sendall(audio.astype("<f4").tobytes())
            except (BrokenPipeError, ConnectionResetError):
                finish()
                raise

        answer = ""
        try:
            phrase_deadline = time.monotonic() + 35
            while True:
                if ended.is_set():
                    finish()
                    raise RuntimeError("问答语音流提前结束。")
                try:
                    phrase = reply.phrases.get(timeout=.05)
                except queue.Empty:
                    if time.monotonic() >= phrase_deadline:
                        raise RuntimeError("8B 没有及时返回下一句。")
                    continue
                if phrase is None:
                    break
                if isinstance(phrase, Exception):
                    raise phrase
                if not answer and not re.search(r"[ぁ-ヿ]", phrase) and len(phrase.strip("「」。！？")) > 8:
                    raise RuntimeError("8B 没有给出可确认的日语回答。")
                if not answer:
                    panel.update("synthesizing", fields={"first_phrase_ms": now_ms(),
                                                         "japanese_ready_ms": reply.japanese_ready_ms})
                send_audio(phrase)
                answer += phrase
                panel.update(fields={"answer_ja": answer})
                if reply.overlap_subtitles:
                    break
                phrase_deadline = time.monotonic() + 35
            if not answer:
                raise RuntimeError("8B 未生成可播放的日语回答。")
            try:
                stream.shutdown(socket.SHUT_WR)
            except OSError:
                finish()
                raise
            if not ended.wait(40):
                raise RuntimeError("输出设备没有确认播放结束。")
            finish()
            if not completed or completed["sent_frames"] != completed["input_frames"]:
                raise RuntimeError("输出设备没有完整播放。")
            panel.update(fields={"playback": completed})
            if reply.overlap_subtitles:
                result = reply.phrases.get(timeout=35)
                if isinstance(result, Exception):
                    panel.update(fields={"subtitle_error": str(result)})
            if reply.compact:
                panel.update(fields={"subtitle_ready_ms": reply.subtitle_ready_ms})
            return answer
        finally:
            reply.cancelled.set()
            resources.close()
            if reader:
                reader.join(timeout=1)


_RADIO_QUESTION = re.compile(r"刚[才刚].{0,16}(?:说|讲|播|报|听|提醒|指令|让|防|守)|"
                             r"(?:为什么|为何|为啥|怎么).{0,12}(?:防守|防住|让我防|守线)|"
                             r"(?:你)?(?:刚[才刚])?(?:都)?(?:说|讲|播|报)了?(?:什么|啥)[？?。]?$|(?:上[一条次]|最后).{0,6}(?:播报|指令|电台|说)|你(?:都)?播了什么")


def asks_about_radio(question, recent):
    return bool(_RADIO_QUESTION.search(question) and
                (recent or re.search(r"电台|播报|指令|让我防|防守|守线|防住", question)))


def radio_instruction(question, recent):
    defence = next((r for r in reversed(recent) if r["code"] == "DEFEND_WINDOW"), None)
    rows = recent[-5:]
    if defence and defence not in rows and re.search("防|守", question):
        rows = [defence, *rows]
    return ("本场最近电台播放回执（按先后）："
            + json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
            + "。询问刚才的指令时，仅依据这些回执。clip是实际选择的原声；complete表示整句播完，"
              "playing、interrupted或failed只确认开过口，不能断言完整说过。"
              "strategy_request是策略原稿，defence是当时的依据。问为什么防守时，"
              "说清当时是哪名后车、在哪里、差距多少；先引用实际播完的日语，再解释原因。"
              "没有对应回执就说没有可确认的记录。保持事实的过去时。")


def race_followup(messages_prefix, question, context):
    prompt = messages_prefix + "\n" + radio_instruction(question, context["recent"])
    return Reply([{"role": "system", "content": prompt}, {"role": "user", "content": question}],
                 recall_readings(question, context["recent"]))


def cockpit_snapshot(client):
    source = client.health().get("session_source")
    if not source:
        raise ValueError("当前电台没有赛车遥测来源。")
    path = Path(source)
    return PublishedSessionProbe(path, stale_after_ms=2000).read_snapshot(), path.parent


def cockpit_gear_control(client, query_kind):
    row, _ = cockpit_snapshot(client)
    state = decode_snapshot(row)
    event = build_snapshot_query_input_event(state=state, query_kind=query_kind).to_dict()
    event["request_id"] = f"cockpit-gear:{uuid.uuid4().hex}"
    return client.call("emit_control_query_bundle", {
        "state": row,
        "bundle": {"input_event": event, "structured_query": {"query_kind": query_kind}},
    })


def spoken_question(text):
    _, rest = WAKE_NAMES.preview_match(text)
    return rest or text


DRIVER_IDENTITY_LINES = {
    "friend": ("君は私のドライバーで、相棒だ、ハヤト。",
               "隼人，你是我的车手，也是我的搭档。"),
    "correction": ("言い方を間違えた。私が話していたハヤトは、目の前の君だ。",
                   "是我刚才说错了。我说的隼人，就是眼前的你。"),
    "identity": ("君はハヤト。私のドライバーだ。",
                 "你是隼人，我的车手。"),
    "followup": ("君がハヤトだと分かっている。さっき君を他人のように呼んだのは私の間違いだ。",
                 "我知道你就是隼人。刚才把你说成别人，是我说错了。"),
}


def driver_identity_reply(question, previous_question=""):
    compact = re.sub(r"[\s，。！？、,.!?]", "", spoken_question(question))
    if re.fullmatch(r"(?:那|所以)?我是谁[呀啊呢吗]?", compact):
        return DRIVER_IDENTITY_LINES["identity"]
    if re.fullmatch(r"你(?:有(?:没有|什么|没有什么)|有没有有什么)朋友[呀啊吗呢]?", compact):
        return DRIVER_IDENTITY_LINES["friend"]
    if re.fullmatch(r"(?:他|隼人)不就是我吗(?:你为什么分不出来我)?|我就是隼人[呀啊]?", compact):
        return DRIVER_IDENTITY_LINES["correction"]
    if re.search(r"我是谁|他不就是我|我就是隼人|分不出", previous_question) and re.fullmatch(
            r"(?:那)?你(?:觉得|为什么|还|还是)?(?:分不出来我|分不出我|认不出我)[吗呀啊]?", compact):
        return DRIVER_IDENTITY_LINES["followup"]
    return None


def cockpit_position_intent(text):
    return bool(POSITION_QUERY.fullmatch(spoken_question(text).strip().rstrip("。！？?!")))


def cockpit_rival_intent(text, focus=()):
    question = re.sub(r"[\s，。！？、,.!?]", "", spoken_question(text))
    match = RIVAL_QUERY.fullmatch(question)
    if match and RIVAL_DETAIL.fullmatch(match["detail"]):
        target = match["target"]
        if target.startswith(("前后", "前车和")):
            return ("front", "rear")
        return ("front",) if target.startswith(("前", "领先")) else ("rear",)
    if RIVAL_FOLLOWUP.fullmatch(question):
        return focus
    return ()


def cockpit_current_state(client, scope):
    row, _ = cockpit_snapshot(client)
    if scope != [row["session_uid"], row["session_epoch"]]:
        raise ValueError("query_snapshot_scope_changed")
    return decode_snapshot(row)


_WING_ASR = re.compile(r"潜域|潜易|钱易|钱已|前易|前已")
_DAMAGE_WORDS = re.compile(r"损[伤章]|受损|损坏|撞坏")
_DAMAGE_PART = re.compile(r"前翼|后翼|尾翼|底板|发动机|引擎|动力总成|轮胎")
_ATTACK_QUESTION = re.compile(r"(?:前面|前车|领先车).{0,16}(?:怎么|如何).{0,12}(?:超|抽头|抽过去|进攻)|(?:现在|这会儿).{0,8}(?:能|可以).{0,6}(?:超车|进攻)|(?:怎么|如何)(?:超车|抽头|进攻)")


def cockpit_wing_intent(result):
    raw = spoken_question(result["transcript_text"])
    candidates = [spoken_question(item.get("text") or "") for item in result.get("candidates") or ()]
    if not _DAMAGE_WORDS.search(raw) or re.search(r"原作|动画|动漫|第.{0,3}[话集]", raw):
        return None
    parts = set(_DAMAGE_PART.findall(raw))
    if "前翼" in parts:
        return "wing" if parts == {"前翼"} else None
    if parts or not _WING_ASR.search(raw):
        return None
    alternatives = {part for text in candidates if _DAMAGE_WORDS.search(text)
                    for part in _DAMAGE_PART.findall(text)}
    return "candidate" if alternatives == {"前翼"} else "clarify"


def cockpit_wing_answer(client, scope, intent):
    clarify = ("フロントウイングの損傷を聞いているのか？", "你问的是前翼损伤吗？")
    if intent == "clarify":
        return clarify
    try:
        values = wing_values(cockpit_current_state(client, scope))
    except (OSError, KeyError, TypeError, ValueError, RuntimeError):
        values = {}
    left, right = values.get("front_left"), values.get("front_right")
    if intent == "candidate" and not any(value is not None and value > 0 for value in (left, right)):
        return clarify
    ja, zh = [], []
    for value, ja_side, zh_side in ((left, "左", "左前翼"), (right, "右", "右前翼")):
        ja.append(f"{ja_side}は{value:g}パーセント。" if value is not None else f"{ja_side}は未確認。")
        zh.append(f"{zh_side}损伤 {value:g}%。" if value is not None else f"{zh_side}读数未确认。")
    return "フロントウイングの損傷。" + "".join(ja), "".join(zh)


def cockpit_attack_window(client, scope, offered=None):
    try:
        state = cockpit_current_state(client, scope)
        target = front_target(state)
        record = state.decision_record
        pick = record.arbitration.get("attack_selection", {}) if record else {}
        instruction = pick.get("instruction") or {}
        clock = state.raw.get("session_time_s")
        deadline = instruction.get("speak_by_s")
        if (not 0 <= now_ms() - state.source_timestamp_ms <= 400
                or target is None or pick.get("target") != target.car_index or not pick.get("id")
                or instruction.get("phase") != "commit" or pick.get("window_supported") is not True
                or pick.get("traffic_close") is not False
                or state.safety_car != "NONE" or state.raw.get("marshal_zone_flag") not in (0, 1)
                or state.raw.get("session_paused") or state.raw.get("pit_status_code") != 0
                or type(clock) not in (int, float) or pick.get("clock_s") != clock
                or type(deadline) not in (int, float) or not math.isfinite(deadline) or deadline <= clock):
            return None
        identity = (target.car_index, pick["id"], instruction.get("action"), instruction.get("condition"))
        if offered is not None and (identity != offered[:-1] or clock >= offered[-1]):
            return None
        return (*identity, deadline)
    except (OSError, KeyError, TypeError, ValueError, RuntimeError):
        return None


def cockpit_position_answer(client, scope):
    try:
        state = cockpit_current_state(client, scope)
    except (OSError, KeyError, TypeError, ValueError, RuntimeError):
        return "最新の順位データを確認できない。", "暂时没有可用的最新名次数据。"
    if state.raw.get("session_type") == "Time Trial":
        return "タイムトライアル中だ。レース順位はない。", "现在是计时赛，没有比赛名次。"
    position = race_position(state)
    if position is None:
        return "現在のレース順位を確認できない。", "当前比赛名次不可用。"
    return f"現在{position}位だ。", f"当前排名第 {position}。"


def cockpit_rival_answer(client, scope, sides):
    unavailable = ("現在の前後関係を確認できない。", "暂时没有可用的最新前后车数据。")
    try:
        state = cockpit_current_state(client, scope)
    except (OSError, KeyError, TypeError, ValueError, RuntimeError):
        return unavailable
    if state.raw.get("session_type") == "Time Trial":
        return ("タイムトライアル中だ。前後のレース相手とタイム差のデータはない。",
                "现在是计时赛，遥测没有前后对手和比赛时差。")
    position = race_position(state)
    if position is None:
        return unavailable

    japanese, chinese = [], []
    for side in sides:
        front = side == "front"
        label_ja, label_zh = ("前の順位", "排名前一位") if front else ("後ろの順位", "排名后一位")
        target = position - 1 if front else position + 1
        if target == 0:
            japanese.append("現在トップだ。順位が上の車はいない。")
            chinese.append("当前排名第一，没有排名在你前面的车。")
            continue
        cars = [car for car in state.rivals if car.position == target and car.car_index != state.player.car_index]
        name = cars[0].name.strip() if len(cars) == 1 else ""
        named = bool(name and not re.fullmatch(r"(?:unknown|car(?: #?\d+)?|driver(?: #?\d+)?)", name, re.I))
        ja = f"{label_ja}は{DRIVER_READINGS.get(name, name)}。" if named else f"{label_ja}のドライバーは確認できない。"
        zh = f"{label_zh}是{name}。" if named else f"暂时无法确认{label_zh}的车手。"
        gap = state.player.gap_ahead_s if front else state.player.gap_behind_s
        confidence = state.player.gap_confidence_ahead if front else state.player.gap_confidence_behind
        if len(cars) == 1 and confidence == "high" and type(gap) in (int, float) and math.isfinite(gap) and gap > 0:
            seconds = f"{gap:.3f}".rstrip("0").rstrip(".")
            ja += f"差は{seconds}秒。"
            zh += f"时差 {seconds} 秒。"
        else:
            ja += "タイム差は確認できない。"
            zh += "时差暂时无法确认。"
        japanese.append(ja)
        chinese.append(zh)
    return "".join(japanese), "".join(chinese)


def switch_verb(text):
    return re.match(r"^(?:请|帮我)?(开启|打开|启动|关闭|关掉|取消|[开关](?=[档挡]位))", spoken_question(text).strip())


def cockpit_gear_intent(result):
    raw = spoken_question(result["transcript_text"])
    primary = corner_gear_command(raw)
    candidates = {command for item in result.get("candidates") or ()
                  if (command := corner_gear_command(spoken_question(item["text"])))}
    if primary:
        return primary if not candidates - {primary} else None
    verb = switch_verb(raw)
    if verb and re.search(r"入弯|出弯|弯道|[档挡]位|换[档挡]", raw) and len(candidates) == 1:
        command = next(iter(candidates))
        expected = "disable" if verb[1] in ("关闭", "关掉", "取消", "关") else "enable"
        if command == expected + "_corner_gear_assist":
            return command
    return None


def unclear_switch(text):
    return bool(switch_verb(text) and not re.search(r"怎么|为什么|是什么|[?？]", text))


def cockpit_tyre_intent(text):
    text = re.sub(r"[\s，。！？、,.!?]", "", spoken_question(text))
    if re.search(r"轮胎|这套胎|车胎|前胎|后胎", text) and re.search(
            r"能撑|撑多久|能跑(?:几|多少)圈|还能用|还剩(?:几|多少)圈|够.*跑完", text):
        return "tyre_wear_outlook"
    if not re.search(r"为什么|怎么造成|刚才.*(?:说|报)", text):
        if re.search(r"轮胎|车胎|[前后]轮", text) and re.search(r"损伤|受损|损坏|坏了", text):
            return "tyre_damage"
        if re.search(r"胎损|胎耗|轮胎(?:磨损|损耗)", text) or re.fullmatch(
                r"(?:帮我|请)?(?:报告|汇报|报一下)胎水", text):
            return "tyre_wear"
    return None


def cockpit_tyre_answer(client, kind):
    try:
        row, directory = cockpit_snapshot(client)
        state = decode_snapshot(row)
    except (OSError, ValueError, RuntimeError):
        return "新しいテレメトリーが届いていない。タイヤの状態は確認できない。", "没有新的遥测，暂不能判断轮胎状态。"
    raw = state.raw
    wear = raw.get("tyres_wear_pct")
    if kind == "tyre_damage":
        return tuple(tyre_damage_report(raw.get("tyres_damage_pct"), wear, language)
                     for language in ("ja", "zh"))

    wheels = tyre_damage_values(wear)
    if len(wheels) != 4:
        if kind == "tyre_wear":
            return "各輪の摩耗率を確認できない。", "四轮磨损读数不全。"
        return "各輪の摩耗データが不足している。残り周回は推定できない。", "分轮磨损数据不足，暂不能估计还能跑几圈。"
    summaries = tuple(tyre_wear_report(state.player.tyre, wheels, language) for language in ("ja", "zh"))
    if kind == "tyre_wear":
        return summaries

    thresholds = assess_domain(state).thresholds
    forecasts = [wear_forecast(state, thresholds, directory, language=language) for language in ("ja", "zh")]
    limits = ("同じタイヤでの摩耗の推移が足りないため、残り周回は推定できない。",
              "同一套胎的连续磨损记录不足，暂不能估计还能跑几圈。")
    return tuple(summary + (forecast or limit) for summary, forecast, limit in zip(summaries, forecasts, limits))


def finish_gear_control(client, panel, result):
    ack = result.get("control_result") or {}
    if not ack:
        panel.update("thinking", fields={"completed": False, "answer_zh": "比赛状态已变化，档位设置未执行。"})
        return
    event = result["output_lifecycle"]["event"]
    ja = next((ja for category, zh, ja in corner_assist_phrases()
               if category == "control" and zh == ack["speak_text"]), "")
    fields = {"answer_zh": ack["speak_text"], "answer_ja": ja, "control": ack}
    panel.update("speaking" if event["event_type"] == "start" else "thinking", fields=fields)
    if event["event_type"] in ("start", "enqueue", "replace_pending"):
        cursor = None
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            batch = client.read_events(cursor=cursor)
            cursor = batch["cursor"]
            terminal = next((r["event"]["event_type"] for r in batch["events"]
                             if r["event"]["output_event_id"] == event["output_event_id"]
                             and r["event"]["event_type"] in ("complete", "cancel", "failed", "suppress")), None)
            if terminal:
                panel.update(fields={"completed": terminal == "complete", "control_audio_event": terminal})
                return
            if not batch["has_more"]:
                time.sleep(.05)
    panel.update(fields={"completed": False, "control_audio_event": event["event_type"]})


def run(directory, helpers, panel):
    player = OUTPUT_HELPER
    # The dashboard can update its recognizer without replacing the signed
    # microphone host already authorized by the driver.
    recognizer = Path(__file__).resolve().parents[2] / "output/macos-voice/cockpit-capture-zh"
    if not recognizer.is_file():
        recognizer = helpers / "capture-zh"
    device, _ = output_device(player)
    settings = json.loads((directory / "settings.json").read_text())
    client = live_speech_client()
    history = []
    last_fiction = ()
    system = "\n".join((BASE_PERSONA, standing_background(), OUTPUT_STYLE))
    feed = Path(settings["feed"])
    def instructions(facts, profile):
        return (system + "\n" + profile_prompt(profile) + "\n现在仪表可用的遥测：" + facts
                + "\n回答当前比赛的名次、对手和时差时，只能用最新遥测。字段缺失或为空就说无法确认。"
                  "原作背景和过去的对话不能作为实赛事实。"
                  "开放回答不得发出立即超车、抽头或改变车道的动作指令。")

    # Warm the same prefix that a confirmed first question will actually use.
    with chat([{"role": "system", "content": system}, {"role": "user", "content": "接続確認。一語で。"}], False) as response:
        prefix_tokens = json.load(response)["prompt_eval_count"]
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        voice_dir = Path(tmp)
        cfg = json.loads((VOICE / "voice.json").read_text())
        for name in ("voice.json", cfg["ja"]["adapter"], cfg["ja"]["prompt"]):
            (voice_dir / name).symlink_to((VOICE / name).resolve())
        resident = []
        with redirect_stdout(sys.stderr):
            # Warm the reference encoder and streaming decoder with no audio device open.
            warm_asset = uuid.uuid4().hex + uuid.uuid4().hex
            synthesize(voice_dir, "ja", [(warm_asset, "準備完了。")], resident=resident,
                       publish_chunk=lambda pcm, rate: None, streaming_interval=0.24)
        def prepare_reply(question, facts, profile, context):
            if calling_asurada(question):
                return Reply(spoken=("聞いているぞ、ハヤト。", "我在听，隼人。")), (), last_fiction
            previous = history[-1][0][0]["content"] if history else ""
            identity = driver_identity_reply(question, previous)
            if identity:
                return Reply(spoken=identity), (), ()
            if asks_about_radio(question, context["recent"]):
                return race_followup(instructions(facts, profile), question, context), (), ()
            fiction, world_note, world_lines = narrative_context(question, last_fiction)
            if history and re.search(r"怎么总是重复|为什么.{0,4}重复|怎么又.{0,3}同一句|别老说同一句", question):
                world_lines = {"前の答えを引きずった。言い直そう、ハヤト。": "我把前一个回答带过来了。隼人，我换个说法。"}
            elif re.search(r"换一?个(?:别的|话题)|换个.{0,3}说|说点别的|聊点别的", question):
                world_lines = {"では、私から聞こう。走っていて、いちばん気持ちがいいのはどんな時だ？": "那这次我来问你。开赛车时，什么样的瞬间让你觉得最痛快？"}
            if not world_note and facts == NO_RACE_DATA:
                if LIVE_POSITION.search(question):
                    world_lines = {"今のレースの順位も、その理由も確認できない。": "我现在查不到这场的名次，也无法判断原因。"}
                elif re.search(r"(?:收到|有数据).{0,7}(?:提醒我|通知我)", question):
                    world_lines = {"今はレースデータが届いていない。受信時の通知も設定されていない。": "现在还没收到比赛数据，也没有设置收到数据的提醒。"}
                elif re.search(r"30数据|三十数据", question):
                    world_lines = {"三十というのは、どの数値のことだ？": "你说的三十是指哪项数据？"}
            if any(isinstance(item, tuple) and item[0] == "clarify_scene" for item in fiction):
                return Reply(spoken=next(iter(world_lines.items()))), (), fiction
            topics = () if world_note else recall_topics(question)
            if not world_note and not topics and history and re.fullmatch(r"(那|那么)?(上次|以前|上回|后来|然后)(呢|怎么样|怎么了)?[？?。]?", question):
                topics = history[-1][2]
            lines = world_lines or recall_lines(profile, topics)
            if os.getenv("ASURADA_COMPACT_CHAT", "1") == "1" and not any((lines, topics, world_note, fiction)):
                previous = history[-1][0][0]["content"] if history else ""
                if not _RACE_CHAT.search(question) and not _RACE_CHAT.search(previous):
                    return Reply(compact_chat_messages(question, history, profile), compact=True), (), ()
            instruction = instructions(facts, profile)
            if context["recent"]:
                instruction += "\n" + radio_instruction(question, context["recent"])
            if world_note:
                instruction += "\n" + world_note
            elif lines:
                instruction += "\n这是档案查询。选择范围与问题相符的完整记录；范围或内容不符时选择无对应记录。"
            messages = [{"role": "system", "content": instruction}]
            dynamic_bytes = len((instruction[len(system):] + question).encode("utf-8"))
            history_budget = CONTEXT_SIZE - prefix_tokens - REPLY_TOKENS - dynamic_bytes - 64
            messages.extend(retained_history(history, profile, history_budget))
            messages.append({"role": "user", "content": question})
            return Reply(messages, lines), topics, fiction

        def normalized(text):
            return text.strip().rstrip("。！？!?").strip()
        pending = None
        rival_focus = ()
        rival_scope = None
        wing_confirmation_scope = None
        wing_status_scope = None
        while True:
            if output_device(player)[0] != device:
                raise RuntimeError("音频输出已切换，问答已停止。")
            draft = None
            def prepare(text):
                nonlocal draft
                if (draft is None and not pending and not corner_gear_command(text)
                        and not unclear_switch(text) and not cockpit_tyre_intent(text)
                        and not _DAMAGE_WORDS.search(text) and not _ATTACK_QUESTION.search(text)
                        and wing_confirmation_scope is None
                        and not cockpit_position_intent(text) and not cockpit_rival_intent(text, rival_focus)
                        and not name_slots(text) and not named_in(text) and "是谁" not in text):
                    facts = race_facts(feed)
                    # Live telemetry is read only after confirmation; speculative
                    # generation is for conversations without changing race facts.
                    if facts == "現在のレースデータは届いていない。":
                        profile = read_profile()
                        context = client.call("radio_context")
                        draft = (normalized(text), facts, profile, context, *prepare_reply(text, facts, profile, context))
            result = capture(recognizer, directory, panel, prepare)
            if result is None:
                if draft:
                    draft[4].cancelled.set()
                continue
            raw = result["transcript_text"]
            command = cockpit_gear_intent(result)
            if command:
                rival_focus, rival_scope = (), None
                if draft:
                    draft[4].cancelled.set()
                end, source = speech_end(result)
                panel.update("thinking", new_turn={"question": raw, "end_source": source,
                             "end_ms": end, "asr_ms": result["ended_at_ms"], "answer_ja": ""})
                try:
                    finish_gear_control(client, panel, cockpit_gear_control(client, command))
                except (OSError, ValueError, RuntimeError):
                    panel.update(fields={"completed": False, "answer_zh": "未确认档位设置结果，请再试一次。"})
                continue
            tyre_kind = cockpit_tyre_intent(raw)
            wing_intent = cockpit_wing_intent(result)
            compact = re.sub(r"[\s，。！？、,.!?]", "", spoken_question(raw))
            confirms_wing = re.fullmatch(r"(?:(?:是的?|对的?)){1,3}(?:前翼)?|前翼", compact)
            asks_wing_status = bool(re.fullmatch(r"(?:为什么|怎么了|出了什么问题吗|为什么出了什么问题吗|为什么查不到)", compact))
            attack_query = bool(_ATTACK_QUESTION.search(spoken_question(raw)))
            previous_question = history[-1][0][0]["content"] if history else ""
            identity_query = driver_identity_reply(raw, previous_question)
            fixed_spoken = None
            if tyre_kind:
                fixed_spoken = cockpit_tyre_answer(client, tyre_kind)
            elif unclear_switch(raw):
                fixed_spoken = ("指示を確認できなかった。ギア案内のオンかオフか、もう一度言ってくれ。",
                                "请再说一次，打开还是关闭档位建议。")
            protected_query = (wing_intent or attack_query or identity_query or (confirms_wing and wing_confirmation_scope is not None)
                               or (asks_wing_status and wing_status_scope is not None))
            position_query = not (fixed_spoken or protected_query) and cockpit_position_intent(raw)
            explicit_sides = cockpit_rival_intent(raw) if not (fixed_spoken or protected_query or position_query) else ()
            sides = explicit_sides or (cockpit_rival_intent(raw, rival_focus) if rival_focus else ())
            decision = Decision(raw, status="live_telemetry") if sides or position_query or protected_query else resolve_person(
                result, pending, previous_question)
            question, pending = decision.question, decision.pending
            candidates = result.get("candidates", [])
            end, source = speech_end(result)
            panel.update("synthesizing" if decision.line else "thinking",
                         new_turn={"question": raw, "end_source": source, "answer_ja": "",
                                   "end_ms": end, "asr_ms": result["ended_at_ms"],
                                   "asr_candidates": candidates, "name_status": decision.status,
                                   "resolved_question": question if question != raw and not pending else ""})
            current, rate = output_device(player)
            if current != device:
                raise RuntimeError("音频输出已切换，问答已停止。")
            facts = race_facts(feed)
            profile = read_profile()
            context = client.call("radio_context")
            scope = context.get("scope")
            binding = tuple(scope or ())
            expired_wing_confirmation = bool(confirms_wing and wing_confirmation_scope is not None
                                             and wing_confirmation_scope != binding)
            if confirms_wing and wing_confirmation_scope == binding:
                wing_intent = "wing"
            wing_confirmation_scope = None
            before_audio = None
            if wing_intent:
                fixed_spoken = cockpit_wing_answer(client, scope, wing_intent)
                if fixed_spoken[1] == "你问的是前翼损伤吗？":
                    wing_confirmation_scope = binding
                wing_status_scope = binding
            elif asks_wing_status and wing_status_scope == binding:
                try:
                    values = wing_values(cockpit_current_state(client, scope))
                except (OSError, KeyError, TypeError, ValueError, RuntimeError):
                    values = {}
                if not any(value is not None for value in values.values()):
                    fixed_spoken = ("最新のフロントウイングのデータがない。損傷は確認できない。",
                                    "现在没有最新的前翼遥测，无法确认有没有损伤。")
                else:
                    fixed_spoken = cockpit_wing_answer(client, scope, "wing")
            elif expired_wing_confirmation:
                fixed_spoken = ("セッションが変わった。フロントウイングの損傷を聞いているのか？",
                                "比赛会话变了。你问的是现在的前翼损伤吗？")
                wing_confirmation_scope = binding
            elif attack_query:
                wing_status_scope = None
                window = cockpit_attack_window(client, scope)
                if window is None:
                    fixed_spoken = ("空きは確認できない。前の車についていこう。", "还没确认有空位，先跟车。")
                else:
                    fixed_spoken = ("前の車についていけ。空きが見えたら仕掛けろ。", "先跟住前车，确认空位再动。")
                    before_audio = lambda: cockpit_attack_window(client, scope, window) is not None
            else:
                wing_status_scope = None
            if position_query:
                fixed_spoken = cockpit_position_answer(client, scope)
            elif sides:
                fixed_spoken = cockpit_rival_answer(client, scope if explicit_sides else rival_scope, sides)
            rival_focus, rival_scope = (sides, scope) if sides and (explicit_sides or rival_scope == scope) else ((), None)
            matched = bool(draft and not fixed_spoken and not decision.line and draft[:4] == (normalized(question), facts, profile, context))
            if draft and not matched:
                draft[4].cancelled.set()
            if fixed_spoken:
                reply, topics, fiction = Reply(spoken=fixed_spoken), (), ()
            elif decision.line:
                reply, topics = Reply(spoken=decision.line), ()
                fiction = world_context(question)[0] if not pending else ()
            else:
                reply, topics, fiction = draft[4:] if matched else prepare_reply(question, facts, profile, context)
            panel.update(fields={"confirmed_ms": now_ms(), "draft_matched": matched,
                                 "relationship_stage": f'H{profile["stage"]}',
                                 "strategy_records": len(profile["strategy"]), "habit_records": len(profile["habit"])})
            reply.confirm(panel)
            try:
                answer = play_reply(panel, reply, voice_dir, resident, client, context, current, rate, end,
                                    before_audio=before_audio)
            except RadioInterrupted as exc:
                panel.update(fields={"completed": False, "interrupted": True, "reason": str(exc)})
                continue
            exchange = [{"role": "user", "content": question}, {"role": "assistant", "content": answer}]
            scoped = topics or profile["strategy"] or profile["habit"]
            if not fixed_spoken and not pending and not calling_asurada(question) and decision.status not in {"cancelled", "unlisted", "unclear"}:
                last_fiction = fiction
                if not any(isinstance(item, tuple) and item[0] == "clarify_scene" for item in fiction):
                    history.append((exchange, profile if scoped else None, topics, fiction))
            panel.update(fields={"completed": True})


if __name__ == "__main__":
    if os.getpgrp() != os.getpid():
        os.setpgid(0, 0)
    directory, helpers = map(Path, sys.argv[1:3])
    panel = Panel(directory)
    try:
        run(directory, helpers, panel)
    except Exception as error:
        panel.update("error", error=str(error) or "问答发生错误。")
        print(repr(error), file=sys.stderr)
        sys.exit(1)
