"""Whole utterances for the cache-only race radio backend."""

import hashlib
import re
from pathlib import Path

from .wheel_telemetry import TYRE_DAMAGE_WARNING_PCT, WHEEL_NAMES, spoken_percent
from .wing_damage import COMPENSATION_TEXT, FRONT_WING_WARNING_PCT, SIDES, wing_radio_text


DRIVER_READINGS = dict([
        ("加斯利", "ガスリー"),
        ("安东内利", "アントネッリ"),
        ("科拉平托", "コラピント"),
        ("比尔曼", "ベアマン"),
        ("勒克莱尔", "ルクレール"),
        ("劳森", "ローソン"),
        ("博托莱托","ボルトレート"), ("哈加","ハジャー"), ("奥康","オコン"),
        ("拉塞尔","ラッセル"), ("斯特罗尔","ストロール"), ("汉密尔顿","ハミルトン"),
        ("皮亚斯特里","ピアストリ"), ("维斯塔潘","フェルスタッペン"), ("角田","ツノダ"),
        ("诺里斯","ノリス"), ("赛恩斯","サインツ"), ("阿尔本","アルボン"),
        ("霍肯伯格","ヒュルケンベルグ"), ("阿隆索","アロンソ"),
])


def key(text):
    # Ignore layout differences, retain punctuation, digits and word order.
    return hashlib.sha256(re.sub(r"\s+", "", text).encode()).hexdigest()


def corner_assist_phrases():
    from .corner_gear_assist import GEAR_DISABLED, GEAR_ENABLED, GEAR_UNAVAILABLE, gear_preview_words, gear_reference_words
    from .radio_turns import verified_phrases
    turns = list(verified_phrases())
    entry_turns = [r for r in turns if not r.get("exit_preview_required")]
    for number, gear in sorted({(r["number"], r["gear"]) for r in entry_turns if not r.get("reference_only")}):
        yield "corner_gear", f"T{number}，{gear}档。", f"第{number}コーナー、{gear}速。"
    references = {
        gear_reference_words(r["gear"], number=r["number"] if r.get("announce_turn") else None)
        for r in entry_turns if r.get("reference_only")
    }
    for zh, ja in sorted(references):
        yield "corner_gear", zh, ja
    previews = {
        gear_preview_words(r["gear"], r["exit_preview_gear"])
        for r in turns if r.get("exit_preview_gear") is not None
    }
    for zh, ja in sorted(previews):
        yield "corner_gear", zh, ja
    for gear in range(2, 9):
        yield "corner_gear", f"出弯用{gear}档。", f"出口は{gear}速。"
    for zh, ja in (GEAR_ENABLED, GEAR_DISABLED, GEAR_UNAVAILABLE):
        yield "control", zh, ja


def race_query_phrases():
    from .capabilities.pit import pit_speed_words
    from .capabilities.resources import ers_deploy_phrases
    from .capabilities.session import race_incident_phrases
    from .drs_radio import drs_position_phrases

    for limit in (None, 60, 80):
        for reason in (False, True):
            yield "pit_speed", *pit_speed_words(limit, reason)
    from .query_voice_segments import FIXED
    for zh, ja in FIXED.items():
        yield "query_clause", zh, ja
    for pct in range(101):
        yield "query_percent", f"{pct}.0%。", f"{pct}.0パーセント。"
    yield from ers_deploy_phrases()
    yield from race_incident_phrases()
    yield from drs_position_phrases()


def tv_reply_phrases():
    from .personality_dialogue import H3_RACE_GOAL_LINES
    from .tv_conversation import conversation_line_ids, conversation_phrases
    from .tv_driving_cards import driving_phrases
    from .tv_vehicle_cards import vehicle_phrases
    from .tv_dialogue import tv_dialogue_line
    from .tv_race_queries import query_phrases
    from .tv_race_radio import race_radio_phrases

    for zh, ja in H3_RACE_GOAL_LINES.values():
        yield "tv_dialogue", zh, ja

    for line_id in conversation_line_ids():
        line = tv_dialogue_line(line_id)
        yield "tv_dialogue", line.chinese, line.japanese
    for source in (race_radio_phrases, query_phrases, conversation_phrases, driving_phrases, vehicle_phrases):
        for _, zh, ja in source():
            yield "tv_dialogue", zh, ja


def wing_corner_phrases():
    for label, loc, direction in (
        ("一号弯", "1コーナー", None),
        ("十一号弯", "11コーナー", "左"),
        ("十七号弯", "17コーナー", "左"),
        ("这条直道末端的弯", "このストレート終端のコーナー", None),
    ):
        corner = dict(label=label, direction=direction)
        turn = "減速してから左へ切れ。" if direction else "減速してからステアリングを切れ。"
        for pct, action in ((31, "早めにブレーキ。"), (40, "進入速度を少し落とせ。")):
            levels = {"front_right": pct}
            zh = wing_radio_text(tuple(levels), corner, levels=levels, corner_only=True)
            yield "wing_corner", zh, f"{loc}、{action}{turn}"
    levels = {"front_right": 31}
    yield "wing_corner", wing_radio_text(
        tuple(levels), {"label": "十一号弯", "entry_reference": True}, levels=levels, corner_only=True
    ), "11コーナー、早めにブレーキ。進入は時速90から95キロ、前輪を左へ5度から9度が目安だ。"
    yield "wing_corner", COMPENSATION_TEXT, "進入前にアクセルを戻せ。ステアリングはゆっくり切れ。"
    for pct in (68, 82):
        levels = {"front_right": pct}
        zh = wing_radio_text(tuple(levels), {"label": "十七号弯", "direction": "左"}, levels=levels)
        yield "wing_corner", zh, (
            f"右フロントウイングに損傷。損傷率{pct}パーセント。"
            "17コーナー、進入速度を少し落とせ。減速してから左へ切れ。"
        )


def phrases():
    fixed = set()
    for source in (race_query_phrases, tv_reply_phrases, corner_assist_phrases):
        for row in source():
            if row[1] not in fixed:
                fixed.add(row[1])
                yield row
    tv_replies = fixed.copy()
    for line in (
        Path(__file__)
        .with_name("voice_assets")
        .joinpath("radio.tsv")
        .read_text()
        .splitlines()
    ):
        row = tuple(line.split("\t"))
        if row[1] in tv_replies:
            continue
        fixed.add(row[1])
        yield row
    for i, word in enumerate("一二三", 1):
        yield "brake_countdown", word, ["イチ！", "に", "さん"][i - 1]
    for row in wing_corner_phrases():
        if row[1] not in fixed:
            yield row
    for i, side in enumerate(SIDES):
        jp = ["左", "右"][i]
        for pct in range(FRONT_WING_WARNING_PCT, 101):
            zh = wing_radio_text([side], levels={side: pct})
            yield (
                "wing",
                zh,
                f"{jp}フロントウイングに損傷。損傷率{pct}パーセント。フロントのグリップが低下する可能性がある。",
            )
    for wheel, jp in zip(
        WHEEL_NAMES.values(), ["左リア", "右リア", "左フロント", "右フロント"]
    ):
        for pct in range(TYRE_DAMAGE_WARNING_PCT, 101):
            yield (
                "tyre_damage",
                f"轮胎受损。{wheel}，{spoken_percent(pct)}。",
                f"タイヤに損傷。{jp}、{pct}パーセント。",
            )
            yield (
                "tyre_wear",
                f"{wheel[:-1]}这条胎，磨损{spoken_percent(pct)}。",
                f"{jp}タイヤ、摩耗率{pct}パーセント。",
            )
    for name, jp in DRIVER_READINGS.items():
        for place, loc in [
            ("直道末端", "ストレートエンド"),
            ("主直道尽头", "メインストレートの終端"),
        ]:
            yield (
                "attack",
                f"{place}找机会，前面是{name}。",
                f"{loc}で仕掛ける機会を探せ。前は{jp}だ。",
            )
            yield (
                "attack",
                f"{place}找机会，你在追近{name}。",
                f"{loc}で仕掛ける機会を探せ。{jp}との差が縮んでいる。",
            )
        yield (
            "defence",
            f"防{name}，直道末端。",
            f"{jp}に注意。ストレートエンドを守れ。",
        )
        yield (
            "defence",
            f"防{name}，直道末端，追得快。",
            f"{jp}に注意。ストレートエンドだ。急速に接近している。",
        )
        for zh,ja in [(f"{name}在后方。",f"後方に{jp}。"), (f"{name}在后。",f"後ろに{jp}。")]:
            if zh not in fixed:
                yield "defence",zh,ja
        for place,location in [("直道","ストレート"),("主直道","メインストレート"),("直道末端","ストレートエンド")]:
            for zh,ja in [(f"后方{name}，守{place}。",f"後ろに{jp}。{location}を守れ。"),
                          (f"{place}防{name}。",f"{location}で{jp}を抑えろ。")]:
                if zh not in fixed:
                    yield "defence",zh,ja
    from .paths import ASSET_ROOT
    from .track_model import load_track_profile

    from .brake_point_assist import BrakePointAssistController
    brakes = BrakePointAssistController()
    brake_zones = set()
    for file in sorted((ASSET_ROOT / "data/tracks").glob("*_segments.json")):
        profile = load_track_profile(file.name[: -len("_segments.json")])
        brake_zones.update(zone.braking_zone_name for zone in brakes._build_targets(profile))
    for name in sorted(brake_zones):
        location = brake_zone_reading(name, "ja")
        yield "brake_target",f"收到。到 {name} 之前，我会给你报三二一。",f"了解。{location}の手前でカウントダウンする。"
        yield "brake_target",f"已取消 {name} 的刹车点提醒。",f"{location}のブレーキング通知を取り消した。"
        yield "brake_target",f"刹车点提醒已开启，目标是 {name}。",f"ブレーキング通知は有効。目標は{location}だ。"
        for value in [.45,.55,.65]:
            seconds=f"{value:.2f}"
            yield "brake_status",f"刹车点提醒已开启，目标是 {name}，当前补偿 {seconds} 秒，我会在最佳刹车点前给你报三二一。",f"ブレーキング通知は有効。目標は{location}。補正は{seconds}秒。制動の手前でカウントダウンする。"
    from .attack_mode import AttackModeController
    from .attack_taxonomy import attack_method_label

    methods = {
        "drs_tow": (
            "ディーアールエスとスリップ",
            "前車につけ。早くスリップを外さず、直線の出力とブレーキング位置を確保しろ。",
        ),
        "pressure_build": (
            "継続的なプレッシャー",
            "圧力をかけ続けろ。無理な仕掛けでタイヤと電力を使うな。",
        ),
        "inside_outbrake": (
            "インからのブレーキング",
            "インで制動を整えろ。位置を取っても出口は譲るな。",
        ),
        "late_braking_lunge": (
            "ブレーキングを遅らせる攻め方",
            "遅く仕掛けても止まれる範囲だ。ロックやアンダーが出たら直ちに中止。",
        ),
        "outside_carry": (
            "アウトからの追い抜き",
            "外側の速度を保て。汚れたラインや出口の狭い側に追い込まれるな。",
        ),
        "switchback": (
            "クロスライン",
            "クリップを奪いに行くな。立ち上がりの姿勢と早い加速を優先しろ。",
        ),
        "traction_pass": (
            "立ち上がりのトラクション",
            "出口のトラクションと直線の初速を確保。コーナーの中で無理に仕掛けるな。",
        ),
        "none": ("未確定", "条件が整うまで待て。"),
    }
    for method, (name, tip) in methods.items():
        label = attack_method_label(method)
        caution = AttackModeController._attack_caution(None, method=method)
        yield (
            "attack_mode",
            f"进攻模式。当前方式 {label}。{caution}",
            f"アタックモード。攻め方は{name}。{tip}",
        )
        if method != "none":
            yield (
                "attack_mode",
                f"进攻模式。当前先不攻。先准备{label}，等待进攻时机。",
                f"アタックモード。まだ仕掛けるな。{name}の準備段階だ。",
            )
            yield (
                "attack_mode",
                f"进攻模式。当前先不攻。当前最像 {label}，但执行条件还没完整。",
                f"アタックモード。今は待て。{name}を狙えるが、まだ条件がそろっていない。",
            )
    for tenth in range(11, 51):
        gap = f"{tenth / 10:.1f}"
        yield (
            "attack_gap",
            f"进攻模式。当前先不攻。前车差距还有 {gap} 秒，还没到进攻距离。",
            f"アタックモード。今は仕掛けるな。前車との差はまだ{gap}秒。好機は来ていない。",
        )
    from .personality_dialogue import PIT_WINDOW_LINES

    ja_pit = [
        "この周のピットインを検討しよう。",
        "この周のピットインを検討できる。",
        "この周のピットイン条件を確認してくれ。",
        "ハヤト、この周にピットに入れるか確認してくれ。",
    ]
    for line, jp in zip(PIT_WINDOW_LINES, ja_pit):
        yield "pit_window", "进站窗口开启。 " + line, "ピットウィンドウが開いた。" + jp
    for base, jp in [
        ("燃油紧张", "燃料が厳しい。"),
        ("轮胎管理", "タイヤをいたわれ。"),
        ("ERS 余量偏低", "イーアールエスの残量が少ない。"),
    ]:
        for lead, prefix in [
            ("注意。 ", "注意。"),
            ("稳住。 ", "落ち着け。"),
            ("", ""),
        ]:
            if lead:
                yield "tone", lead + base, prefix + jp
            if base == "燃油紧张":
                yield (
                    "fuel",
                    lead + base + "。安全时可提前收油。",
                    prefix + jp + "安全なら早めにアクセルを戻せ。",
                )
    # Fixed acknowledgements use the same speech-act renderer as the live radio.
    from .capabilities.radio import response
    from .radio_understanding import TOPICS

    topics = {
        "attack": "アタック",
        "defend": "防御",
        "pit": "ピットイン",
        "fuel": "燃料節約",
        "wing": "フロントウイング",
        "tyre": "タイヤ",
        "control": "コース規制",
        "other": "その他の件",
    }
    for topic in list(TOPICS) + [None]:
        label = topics.get(topic, "先ほどの件")
        for act, translation in [
            ("hold", f"了解。{label}については少し待とう。"),
            ("commit", f"了解。{label}についての君の判断を確認した。"),
            ("decline", f"了解。今回は{label}を見送る。"),
        ]:
            if topic == "attack" and act in ("hold", "commit"):
                continue
            text, _ = response(
                state=None,
                query_kind="radio_reply",
                schema_metadata={
                    "semantic_metadata": {"radio_topic": topic, "radio_act": act}
                },
            )
            yield "radio_reply", text, translation
    # Control feedback generated by the default brake compensation dial.
    for value in [0, 1.5] + [(5 + 10 * n) / 100 for n in range(15)]:
        seconds = f"{value:.2f}"
        yield (
            "brake_control",
            f"当前刹车点提醒是关闭的。当前补偿 {seconds} 秒。",
            f"ブレーキング通知は停止中。補正は{seconds}秒。",
        )
        yield (
            "brake_control",
            f"收到。刹车点提醒提前一点，当前补偿 {seconds} 秒。",
            f"了解。通知を早めた。補正は{seconds}秒。",
        )
        yield (
            "brake_control",
            f"收到。刹车点提醒晚一点，当前补偿 {seconds} 秒。",
            f"了解。通知を遅らせた。補正は{seconds}秒。",
        )

def brake_zone_reading(name, language):
    if name=="S Curves Entry":
        return "S弯入口" if language=="zh" else "エス字の入口"
    match = re.search(r"(?:Corner |T)0*(\d+)", name)
    if not match:
        return name
    number=match.group(1)
    if name.startswith("Corner "):
        return number+"号刹车区" if language=="zh" else "ブレーキ区間"+number+"番"
    return number+"号弯刹车区" if language=="zh" else "第"+number+"コーナーのブレーキング区間"
