"""Short, session-local history of radio clips with playback evidence."""
from collections import deque
import time


class RadioRecall:
    def __init__(self):
        self.rows = deque(maxlen=32)
        self.current = None

    def begin(self, job, state):
        self.current = None
        meta = job.metadata
        if not meta.get("race_voice_spoken") or job.source_kind == "query_response":
            return
        defence = meta.get("defence_window") or {}
        self.current = {
            "id": job.output_event_id, "code": job.action_code,
            "language": meta.get("race_voice_language"), "clip": meta["race_voice_spoken"],
            "lap": state.lap_number if state else None,
            "session_s": state.raw.get("session_time_s") if state else None,
            "strategy_request": job.speak_text, "caption": meta.get("race_voice_caption"),
            "defence": {k: defence[k] for k in ("name", "place", "gap_s", "rear_distance_m")
                        if defence.get(k) is not None},
        }

    def observe(self, handle, terminal=None):
        row = self.current
        if row is None:
            return
        # A backend start is not evidence that the device presented any frames.
        presented = (getattr(handle, "timing", None) or {}).get("presentation_wall_ms")
        if terminal == "complete" or (presented is not None and presented <= time.time() * 1000) or "status" in row:
            if "status" not in row:
                self.rows.append((time.monotonic(), row))
            row["status"] = terminal or "playing"
        if terminal:
            self.current = None

    def recent(self):
        return [row.copy() for stamp, row in self.rows if time.monotonic() - stamp <= 180]

def recall_readings(question, recent):
    """Bind a quotation or a defence explanation to one verified radio receipt."""
    import re
    from .race_voice_catalog import DRIVER_READINGS

    defending = re.search(r"防|守", question)
    if defending:
        named = [name for name in DRIVER_READINGS if name in question]
        row = next((r for r in reversed(recent) if r["code"] == "DEFEND_WINDOW"
                    and (not named or r["defence"].get("name") in named)), None)
    elif re.search(r"(?:说|讲|播|报|喊|提[示醒]).{0,8}(?:什么|啥|哪句)|(?:重[播复]|再说).{0,6}(?:刚才|上一|一遍)", question):
        row = recent[-1] if recent else None
    else:
        return None
    if row is None:
        return ({"直近の無線に、確認できた防御指示はない。": "最近的电台记录里，查不到已开播的防守提示。"}
                if defending else {"直近の無線に、確認できた放送はない。":"最近没有可确认的电台播报。"})
    if row["status"] == "complete":
        jp = f'「{row["clip"].rstrip("。")}」と伝えた。'
        caption = (row.get("caption") or row["clip"]).rstrip("。")
        zh = f'电台播的是「{caption}」。'
    else:
        jp = "この無線は始まったが、最後まで流れた記録はない。"
        zh = "这条电台已经开口，尚无整句播完的回执。"
    if defending:
        data = row["defence"]
        if not data:
            return {jp+"当時の判断材料は残っていない。":zh+"当时的防守依据没有记录。"}
        driver = data.get("name") or "后车"
        name = DRIVER_READINGS.get(driver, "後続車")
        place = data.get("place")
        loc = {"主直道尽头":"メインストレートの終端","直道末端":"ストレートエンド",
               "直道尽头":"ストレートエンド","直道":"ストレート","主直道":"メインストレート"}.get(place)
        gap = data.get("gap_s")
        if gap is not None:
            delta = f"{gap:.2f}"
            jp += f'{loc+"で" if loc else ""}{name}が{delta}秒後方まで迫っていたからだ。'
            zh += f'{("当时在"+place+"，") if loc else "当时"}{driver}已经逼近到车后{delta}秒。'
        else:
            jp += f'{name}が後方から迫っていたからだ。'
            zh += f'当时{driver}正从后方逼近。'
    return {jp:zh}
