"""Vehicle and traffic radio lines grounded in the player's current game frame."""

import math
import re

from .assessment import valid_percentage
from .personality_runtime import RACE_SESSIONS
from .track_model import load_track_profile
from .tv_dialogue import tv_dialogue_line
from .tv_race_queries import _no_car_damage


# Full matches prevent a status answer swallowing a setup command, an
# explanation request or an unrelated second question.
QUESTIONS = {
    "system_check": r"(?:车损和故障检查|车损和故障自检|全车自检)(?:通过了吗|过了吗)",
    "corner_contact": r"(?:和前车|跟前车)(?:并排进弯|并排抢弯|一起抢同一个弯)(?:会碰到吗|会撞上吗|最坏会怎么样|有什么风险)",
    "rival_fault": r"(?:前车|前面那辆车)(?:开得不稳|跑得不稳)(?:是故障吗|是出故障了吗)",
    "unpaved_time": r"我(?:们)?冲出赛道多久了|(?:四轮|四个轮子)(?:离开|驶离)(?:铺装路面|硬质路面)(?:多久了|多长时间了|几秒了)",
    "ambient_temperature": r"(?:现在气温多少度|现在气温几度)|(?:这里|现在|目前)?(?:赛道|赛场|比赛现场)(?:现在的|的|当前的)?(?:环境气温|气温|空气温度)(?:是|有)?(?:多少度|多少|几度)",
    "engine": r"引擎(?:状况如何|状态怎么样|还撑得住吗)|发动机(?:状况如何|状态怎么样|还撑得住吗)",
    "transmission": r"(?:传动系统|传动系)(?:怎么样|损伤严重吗)",
    "leader": r"(?:离|距离|和|跟|与)?(?:第一名|领跑车|领头车|头车)(?:还)?(?:差多少秒|差多少|差多久|有多少差距|相差多少)",
    "rear_pair": r"(?:后面|身后)(?:那)?两辆车(?:离我多远|在哪|有多近)",
    "inspection": r"(?:帮我)?(?:检查一下车损|检查各部位的损伤|做个车损检查|做一次车损检查|跑一遍车损自检|车损自检)",
    "continue": r"(?:赛车|我|我们)?(?:还能行驶吗|还能继续比赛吗|还能开吗)",
    "front_eta": r"(?:按现在的速度|照这个速度|如果速度不变)(?:多久|几秒)(?:能)?(?:追上|接近)前车",
    "lapped": r"(?:前面|前方)(?:有几辆|有没有)(?:被套圈的车|被套圈车|慢一圈的车)",
    "rear_closing": r"(?:后车|后面的车|后面那辆车)(?:在逼近吗|追得快吗|追上来了吗|追得很快吗)",
    "balance": r"(?:车身|赛车)(?:现在)?(?:稳吗|稳定吗|平衡怎么样)",
    "body": r"(?:车身|车体)(?:损伤严重吗|损坏严重吗|伤得重吗)",
    "rain": r"(?:(?:接下来|未来|这)?(?:十分钟|一会儿)(?:内)?(?:下雨的可能性大吗|会下雨吗|下雨概率高吗|容易下雨吗)|(?:低气压)?会下雨吗)",
    "contact_inspection": r"(?:刚才|刚刚)(?:撞|蹭|碰)(?:了)?一下(?:车(?:有事吗|有损伤吗|伤到哪[儿里]了)|帮我看看车损)",
    "overall": r"(?:赛车|车子)(?:的)?机械状态(?:怎么样|好吗)|整车机械状况怎么样",
}

def _topic(text):
    text = re.sub(r"[？?，,。！!\s]", "", text).upper()
    text = text.removeprefix("阿斯拉达").removeprefix("阿斯拉達")
    return next((kind for kind, pattern in QUESTIONS.items() if re.fullmatch(pattern, text)), None)


def vehicle_question(text):
    return isinstance(text, str) and _topic(text) is not None


def _num(value, low, high):
    return type(value) in (int, float) and math.isfinite(value) and low <= value <= high


def _words(suffix, zh=None, ja=None, use="adapted"):
    line = tv_dialogue_line("tv" + suffix)
    if zh is None:
        zh, ja, use = line.chinese, line.japanese, "exact"
    return dict(tv_dialogue_id=line.line_id, tv_dialogue_use=use,
                tv_dialogue_zh=zh, tv_dialogue_ja=ja)


def _sentence(suffix, index):
    line = tv_dialogue_line("tv" + suffix)
    zh = line.chinese.rstrip("。").split("。")
    if index == 1 and len(zh) == 1:
        zh = zh[0].rsplit("，", 1)
    zh, ja = zh[index] + "。", line.japanese.split("。")[index] + "。"
    return _words(suffix, zh, ja, "excerpt")


def _engine_strain_words():
    line = tv_dialogue_line("tv03-092973")
    # Standalone radio updates have no preceding comparison with the driver.
    return _words("03-092973", line.chinese.replace("也", "", 1), line.japanese.replace("も", "が", 1))


def _values(raw, field):
    values = raw.get(field)
    if isinstance(values, (tuple, list)) and len(values) == 4 and all(valid_percentage(v) is not None for v in values):
        return values
    return ()


def _damage_packet(raw):
    return bool(_values(raw, "tyres_damage_pct") and _values(raw, "brakes_damage_pct"))


def _engine_healthy(raw):
    parts = raw.get("engine_components_damage_pct") or {}
    return (_damage_packet(raw) and valid_percentage(raw.get("engine_damage_pct")) == 0
            and all(valid_percentage(parts.get(key)) == 0 for key in
                    ("mguh", "energy_store", "control_electronics", "ice", "mguk", "turbo_charger"))
            and raw.get("engine_blown") is False and raw.get("engine_seized") is False)


def _wings(raw):
    values = raw.get("wing_damage_pct") or {}
    return [(zh, ja, values.get(key)) for key, zh, ja in (
        ("front_left", "左前翼", "左フロントウイング"), ("front_right", "右前翼", "右フロントウイング"),
        ("rear", "尾翼", "リアウイング"))]


def _structural(raw):
    return _wings(raw) + [(zh, ja, raw.get(field)) for field, zh, ja in (
        ("floor_damage_pct", "底板", "フロア"), ("diffuser_damage_pct", "扩散器", "ディフューザー"),
        ("sidepod_damage_pct", "侧箱", "サイドポッド"))]


def _green(state):
    return (state.safety_car == "NONE" and state.raw.get("pit_status_code") == 0
            and state.raw.get("result_status") == 2 and state.raw.get("marshal_zone_flag") not in (3, 4)
            and not state.raw.get("session_paused") and not state.raw.get("pit_lane_timer_active")
            and state.raw.get("track_status") not in (3, 4, "YELLOW", "RED"))


def _nearby(state, *, rear=False, lapped=False, distance=150):
    player = state.player
    position = player.lap_distance_m
    if not _green(state) or not _num(position, 0, 30_000) or player.speed_kph < 30:
        return []
    found = []
    for rival in state.rivals:
        if (rival.car_index == player.car_index or rival.pit_status != "NONE" or "not_racing" in rival.status_tags
                or rival.lap != player.lap - int(lapped) or not _num(rival.lap_distance_m, 0, 30_000)
                or not 1 <= rival.position <= 22 or rival.speed_kph < 30):
            continue
        delta = (rival.lap_distance_m - position) * (-1 if rear else 1)
        if 2 < delta <= distance and (not lapped or rival.position > player.position):
            found.append((delta, rival))
    return sorted(found, key=lambda item: item[0])


def _contest_at_corner(state):
    rival = next((r for _, r in _nearby(state, distance=30) if r.position == state.player.position - 1), None)
    profile = load_track_profile(state.track)
    if rival is None or profile is None:
        return False
    approach = state.player.speed_kph / 3.6 * 2
    return any(apex.distance_m - approach <= state.player.lap_distance_m < rival.lap_distance_m <= apex.distance_m
               for apex in profile.corner_apexes)


def _closing(state, *, rear):
    if not _num(state.raw.get("brake"), 0, .08) or not _num(state.raw.get("steer"), -.2, .2):
        return None
    player = state.player
    profile = load_track_profile(state.track)
    for distance, rival in _nearby(state, rear=rear):
        if rival.position != player.position + (1 if rear else -1) or not profile:
            continue
        # A bare speed difference across a braking point cannot establish convergence.
        shared = next((seg for seg in profile.semantic_segments if
                       seg.zone_type in ("straight", "deployment_straight", "drs_straight") and seg.start_m <= min(player.lap_distance_m, rival.lap_distance_m)
                       and max(player.lap_distance_m, rival.lap_distance_m) < seg.end_m), None)
        if shared is None:
            continue
        rate = (rival.speed_kph - player.speed_kph) * (1 if rear else -1) / 3.6
        if rate < 4:
            continue
        eta = distance / rate
        if 2.5 <= eta <= 9 and max(player.speed_kph, rival.speed_kph) * eta / 3.6 < shared.end_m - min(player.lap_distance_m, rival.lap_distance_m):
            return rival, eta
    return None


def _vehicle_line(state, topic):
    raw = state.raw
    if raw.get("session_type") not in RACE_SESSIONS or raw.get("session_paused"):
        return None
    dmg = _damage_packet(raw)
    player = state.player
    if topic == "system_check" and _no_car_damage(raw):
        return _words("02-024675", "已检查的部位和故障项，全部通过。", "点検した各部と故障項目はすべてクリア。")
    if topic == "corner_contact" and _contest_at_corner(state):
        return _words("33-113539", "危险。最坏的情况会和前车发生接触。", "危険だ。最悪の場合、前走車と接触する。")
    if topic == "rival_fault":
        rivals = [r for _, r in _nearby(state) if r.position == player.position - 1]
        if len(rivals) == 1 and rivals[0].engine_damage_pct in (None, 0):
            return _words("34-080664", "尚未确认有故障。", "トラブルは確認できない。", "excerpt")
    if topic == "unpaved_time" and raw.get("pit_status_code") == 0 and raw.get("result_status") == 2:
        since = (raw.get("tv_vehicle_edges") or {}).get("unpaved")
        now, surface = raw.get("session_time_s"), raw.get("wheel_surface_type")
        if (_num(now, 0, 86400) and _num(since, 0, now) and now - since >= 1
                and isinstance(surface, (tuple, list)) and len(surface) == 4
                and all(type(v) is int and v in (4, 6, 7) for v in surface)):
            elapsed = int(now - since)
            return _words("16-075686", f"四轮驶离铺装路面已经 {elapsed} 秒。", f"四輪が舗装路を外れてから{elapsed}秒経過。", "telemetry")
    if topic == "ambient_temperature" and type(raw.get("air_temperature_c")) is int and -40 <= raw["air_temperature_c"] <= 70:
        return _temperature_words(raw["air_temperature_c"])
    if topic == "engine" and dmg:
        if _num(raw.get("engine_damage_pct"), 60, 99) and raw.get("engine_blown") is False and raw.get("engine_seized") is False and _num(raw.get("rpm"), 1000, 20_000):
            return _engine_strain_words()
        if _engine_healthy(raw) and _num(raw.get("rpm"), 1000, 20_000):
            return _sentence("23-068089", 1)
    gearbox = valid_percentage(raw.get("gearbox_damage_pct"))
    if topic == "transmission" and dmg and gearbox is not None and gearbox >= 40:
        return _words("05-026188", f"传动系统吃了不少苦头。变速箱损伤 {gearbox:g}%。", f"駆動系がだいぶ参っている。ギアボックスの損傷率は{gearbox:g}パーセント。", "telemetry")
    if topic == "leader" and raw.get("timing_mode") == "race_like" and raw.get("result_status") == 2 and 1 < player.position <= 22:
        gap = raw.get("official_delta_to_race_leader_s")
        if _num(gap, .001, 3599.99):
            if gap < 60:
                return _words("11-062745", f"目前差{gap:g}秒。", f"現在、{gap:g}秒の差。", "telemetry")
            minutes = int(gap // 60)
            return _words("30-109478", f"相差{minutes}分{gap % 60:g}秒。", f"{minutes}分{gap % 60:g}秒差。", "telemetry")
    if topic == "rear_pair":
        pair = _nearby(state, rear=True, distance=65)[:2]
        if len(pair) == 2:
            (a, first), (b, second) = pair
            return _words("11-095580", f"{first.name} 在车后 {a:.0f} 米，{second.name} 在车后 {b:.0f} 米。", f"{first.name}は後方{a:.0f}メートル、{second.name}は後方{b:.0f}メートル。", "telemetry")
    if topic in {"inspection", "contact_inspection"} and dmg:
        if _no_car_damage(raw):
            return _words("26-067808")
        parts = _structural(raw) + [("变速箱", "ギアボックス", gearbox), ("引擎", "エンジン", raw.get("engine_damage_pct"))]
        damaged = [(zh, ja, v) for zh, ja, v in parts if _num(v, 1, 100)]
        if damaged:
            zh, ja, value = max(damaged, key=lambda item: item[2])
            suffix = "35-105478" if topic == "contact_inspection" else "11-120716"
            line = tv_dialogue_line("tv" + suffix)
            return _words(suffix, line.chinese + f"{zh}损伤 {value:g}%。", line.japanese + f"{ja}の損傷率は{value:g}パーセント。", "telemetry")
    if topic == "continue" and dmg and raw.get("result_status") in (4, 7) and any(raw.get(key) is True for key in ("engine_blown", "engine_seized")):
        if player.speed_kph == 0:
            return _words("31-086147")
        return _sentence("11-121115", 1)
    if topic == "front_eta" and (item := _closing(state, rear=False)):
        rival, eta = item
        return _words("16-094342", f"速度不变，大约 {eta:.1f} 秒后接近 {rival.name}。", f"この速度差なら、約{eta:.1f}秒後に{rival.name}に接近。", "telemetry")
    if topic == "lapped" and len(_nearby(state, lapped=True)) == 2:
        return _words("18-101971")
    if topic == "rear_closing" and (item := _closing(state, rear=True)):
        rival, _ = item
        line = tv_dialogue_line("tv30-120524")
        return _words("30-120524", line.chinese.replace("有赛车", "的 " + rival.name + " 正在"), line.japanese.replace("マシンあり", f"{rival.name}あり"), "telemetry")
    if topic == "balance" and _green(state) and state.assessment and state.assessment.labels.dynamics_state == "stable":
        slip = raw.get("wheel_slip_ratio") or ()
        if player.speed_kph > 60 and len(slip) == 4 and all(_num(v, -.08, .08) for v in slip):
            return _words("23-066102", "车身目前稳定。", "マシンは現在安定している。")
    if topic == "body" and dmg:
        major = [(zh, ja) for zh, ja, v in _structural(raw) if _num(v, 50, 100)]
        if len(major) >= 4:
            zh, ja = zip(*major)
            return _words("24-041567", "车身多处已经损坏。" + "、".join(zh) + "。", "ボディの各部が破損している。" + "、".join(ja) + "。", "telemetry")
    if topic == "rain":
        row = raw.get("tv_rain_next_10m")
        if (isinstance(row, (tuple, list)) and len(row) == 3 and _num(row[0], 1, 10)
                and _num(row[1], 0, 20) and row[2] in (0, 1, 2) and state.weather in ("Clear", "LightCloud", "Overcast")):
            return _words("33-054211", f"{row[0]} 分钟后的预报，下雨的概率很低，{row[1]}%。", f"{row[0]}分後の予報では、雨の確率は低い。{row[1]}パーセント。", "telemetry")
    if topic == "overall" and _no_car_damage(raw) and _engine_healthy(raw) and _num(raw.get("rpm"), 1000, 20_000):
        return _words("19-028787", "已检查的机械部件，状态良好。", "点検した機械部分は快調だ。")
    return None


def vehicle_query_words(state, text):
    return _vehicle_line(state, _topic(text)) if isinstance(text, str) else None


def _temperature_words(value):
    original = _sentence("35-107110", 0)
    if value == 9:
        return original
    return _words("35-107110", original["tv_dialogue_zh"].replace("九度", f"{value}度"),
                  original["tv_dialogue_ja"].replace("九度", f"{value}度"), "telemetry")


def vehicle_alert_words(state, action_code, fallback_text):
    # Safety and tactical strategy messages retain all of their original detail.
    if state.raw.get("session_type") not in RACE_SESSIONS or state.raw.get("session_paused"):
        return None
    if action_code == "NONE":
        return next(vehicle_idle_reports(state), None)
    return None


def vehicle_idle_reports(state):
    if state.raw.get("session_type") not in RACE_SESSIONS or state.raw.get("session_paused"):
        return
    edges = state.raw.get("tv_vehicle_edges") or {}
    if "terminal" in edges and (words := _vehicle_line(state, "continue")):
        yield {**words, "tv_alert_key": f"dnf:{edges['terminal']}"}
    if not _green(state):
        return None
    if "engine" in edges and (words := _vehicle_line(state, "engine")) and words["tv_dialogue_id"] == "tv03-092973":
        yield {**words, "tv_alert_key": f"engine:{edges['engine']}"}
    if "body" in edges and _vehicle_line(state, "body"):
        yield {**_words("24-041567", "车身多处已经损坏。", "ボディの各部が破損している。"),
                "tv_alert_key": f"body:{edges['body']}"}
    if (item := _closing(state, rear=True)):
        rival, eta = item
        yield {**_pursuer_words(rival.position),
                "tv_alert_key": f"rear:{rival.car_index}:{state.lap_number}", "tv_max_seconds": eta - 1}
    if (match := _vehicle_line(state, "lapped")):
        pair = _nearby(state, lapped=True)
        profile = load_track_profile(state.track)
        if (not profile or not _num(state.raw.get("brake"), 0, .08)
                or not _num(state.raw.get("steer"), -.2, .2)):
            return None
        segment = next((seg for seg in profile.semantic_segments
                        if seg.zone_type in ("straight", "deployment_straight", "drs_straight")
                        and seg.start_m <= state.player.lap_distance_m < seg.end_m), None)
        if not segment:
            return None
        time_to_corner = (segment.end_m - state.player.lap_distance_m) / (state.player.speed_kph / 3.6)
        time_to_cars = min(distance / max((state.player.speed_kph - car.speed_kph) / 3.6, .1)
                           for distance, car in pair)
        budget = min(time_to_corner, time_to_cars) - 1.
        if budget >= 2.5:
            yield {**match, "tv_alert_key": "lapped:" + ":".join(str(car.car_index) for _, car in pair),
                    "tv_max_seconds": min(5.0, budget)}


def _pursuer_words(rank):
    line = tv_dialogue_line("tv18-114467")
    return _words("18-114467", line.chinese.replace("有车", f"第{rank}名"),
                  line.japanese.replace("後方", f"{rank}位の車が後方"), "telemetry")


def vehicle_phrases():
    # Every fixed rendering below is also produced by the ordinary selector.
    strain = _engine_strain_words()
    yield strain["tv_dialogue_id"], strain["tv_dialogue_zh"], strain["tv_dialogue_ja"]
    for suffix in ("18-101971", "26-067808", "31-086147"):
        line = tv_dialogue_line("tv" + suffix)
        yield line.line_id, line.chinese, line.japanese
    for suffix, index in (("23-068089", 1), ("11-121115", 1)):
        words = _sentence(suffix, index)
        yield words["tv_dialogue_id"], words["tv_dialogue_zh"], words["tv_dialogue_ja"]
    for value in range(-10, 51):
        words = _temperature_words(value)
        yield words["tv_dialogue_id"], words["tv_dialogue_zh"], words["tv_dialogue_ja"]
    for rank in range(2, 23):
        words = _pursuer_words(rank)
        yield words["tv_dialogue_id"], words["tv_dialogue_zh"], words["tv_dialogue_ja"]
    for suffix, zh, ja in (
        ("02-024675", "已检查的部位和故障项，全部通过。", "点検した各部と故障項目はすべてクリア。"),
        ("33-113539", "危险。最坏的情况会和前车发生接触。", "危険だ。最悪の場合、前走車と接触する。"),
        ("34-080664", "尚未确认有故障。", "トラブルは確認できない。"),
        ("24-041567", "车身多处已经损坏。", "ボディの各部が破損している。"),
        ("19-028787", "已检查的机械部件，状态良好。", "点検した機械部分は快調だ。"),
        ("23-066102", "车身目前稳定。", "マシンは現在安定している。"),
    ):
        yield "tv" + suffix, zh, ja
