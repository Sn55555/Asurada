"""Canonical safety-car status; unavailable is distinct from no intervention."""
SAFETY_CAR_NAMES = {0: 'NONE', 1: 'FULL', 2: 'VSC', 3: 'FORMATION'}


def normalize_race_control(value):
    return value if isinstance(value, str) and value in SAFETY_CAR_NAMES.values() else None


def decode_race_control(value):
    return SAFETY_CAR_NAMES.get(value) if type(value) is int else None


def race_control_active(value):
    return normalize_race_control(value) in ('FULL', 'VSC', 'FORMATION')


def describe_race_control(value):
    value = normalize_race_control(value)
    if value is None:
        return '赛道管制数据不可用'
    return '无赛道管制' if value == 'NONE' else f'{value} 阶段'


SC_DEPLOYED = "安全车出动。"
SC_RETURNING = "安全车本圈驶离，准备重启。"
SC_RETURNED = "安全车已驶离。"
SC_LEAVING = "SAFETY_CAR_LEAVING"


def physical_sc_event(state):
    detail = state.raw.get("event_detail") or {}
    if state.raw.get("event_code") == "SCAR" and isinstance(detail, dict) and detail.get("safety_car_type") == 1:
        return detail.get("event_type")
    return None


class SafetyCarRadio:
    """One deployment and one departure per intervention, across repeated telemetry."""

    def __init__(self):
        self.scope = None
        self.mode = None
        self.last_ms = None
        self.last_event = None
        self.phase = 0
        self.departure_heard = False
        self.pending = None
        self.revision = 0
        self.expires_ms = None

    def _offer(self, text, expires_ms=None):
        self.pending = text
        self.expires_ms = expires_ms
        self.revision += 1

    def observe(self, state):
        scope = (state.session_uid, state.session_epoch)
        if self.scope is None or scope[0] != self.scope[0]:
            self.__init__()
        rewind = self.scope is not None and self.scope != scope
        self.scope = scope
        now = state.source_timestamp_ms
        mode = normalize_race_control(state.safety_car)
        event = physical_sc_event(state)
        fresh_event = event is not None and event != self.last_event
        self.last_event = event
        if rewind:
            # Keep an announcement already heard during the same intervention.
            # An unheard departure from the abandoned timeline must not carry over.
            self.last_ms = None
            fresh_event = False
            if self.pending in (SC_RETURNING, SC_RETURNED):
                self._offer(None)
            self.phase = 0
        if mode is None:
            return
        if mode != self.mode or (mode == "FULL" and fresh_event and event == 0 and self.phase):
            confirmed_exit = (self.mode == "FULL" and self.last_ms is not None
                              and (0 <= now - self.last_ms <= 5000 or fresh_event and event in (2, 3)))
            if mode == "NONE" and confirmed_exit and not self.departure_heard:
                self._offer(SC_RETURNED, now + 5000)
            elif race_control_active(mode):
                self._offer(SC_DEPLOYED if mode == "FULL" else "赛道管制")
            else:
                self._offer(None)
            self.departure_heard = False
            self.phase = 0
            self.mode = mode
        if mode == "FULL" and fresh_event and event in (1, 2, 3) and event > self.phase:
            self.phase = event
            if not self.departure_heard:
                self._offer(SC_RETURNING if event == 1 else SC_RETURNED, now + 5000)
        self.last_ms = now
        if self.expires_ms is not None and now > self.expires_ms:
            self._offer(None)

    def current(self, state):
        if (state is None or self.scope != (state.session_uid, state.session_epoch)
                or state.safety_car != self.mode or state.raw.get("result_status") in (3, 4, 5, 6, 7)):
            return None
        return self.pending

    def started(self):
        if self.pending in (SC_RETURNING, SC_RETURNED):
            self.departure_heard = True
        self._offer(None)
