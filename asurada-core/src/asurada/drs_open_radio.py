"""Report a fresh closed-to-open DRS transition once during a race."""
from math import isfinite

START = "DRS_BOOST_START"
CAPTION = "推进器启动。"
READING = "ブーストポッド作動。"


class DrsOpenRadio:
    def __init__(self):
        self.previous = None
        self.last_time = None
        self.pending = None

    def observe(self, packets, session):
        lap = packets["LapData"]
        now = lap["header"].get("session_time_s")
        opened = packets["CarTelemetry"]["body"].get("drs")
        if type(now) not in (int, float) or not isfinite(now):
            self.previous = self.pending = None
            return
        if self.last_time is not None:
            if now <= self.last_time:
                return
            if now - self.last_time > .25:
                self.previous = self.pending = None
        self.last_time = now
        if (type(opened) is not bool or session.get("session_type") not in (10, 15, 16)
                or session.get("game_paused") or session.get("is_spectating")
                or packets["CarStatus"]["body"].get("network_paused")
                or lap["body"].get("result_status") != 2 or lap["body"].get("pit_status") != 0):
            self.previous = self.pending = None
            return
        if not opened:
            self.pending = None
        elif self.previous is False:
            self.pending = {"at": now, "code": START}
        self.previous = opened

    def take(self, now):
        cue = self.pending
        if cue is None or now < cue["at"]:
            return None
        self.pending = None
        if now - cue["at"] <= .15:
            return cue
