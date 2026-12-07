"""Reconcile every reviewed source card with its disposition and its recorded voice-entry tests."""
import argparse
from collections import Counter, defaultdict
import csv
import json
import os
import re
from pathlib import Path
import tempfile
from unittest.mock import patch
import wave

from asurada.race_voice_catalog import key
from asurada.personality_voice_worker import valid_voice_file
from asurada.tv_dialogue import tv_dialogue_lines, tv_dialogue_episode_reviews

PROJECT = Path(__file__).resolve().parents[2]
ASSETS = PROJECT / "asurada-core/src/asurada/dialogue_assets"
AUDIT = PROJECT / "output/tv-race-audit"
REPORT = PROJECT / "doc/v2.1/TV台词逐卡接入与回放.md"
ORIGINAL = set("""
tv18-059462 tv03-104033 tv28-031734 tv23-069262 tv28-068915 tv02-123043 tv07-108257
tv36-080295 tv07-091524 tv01-087485 tv24-042186 tv24-106541 tv03-115374 tv02-061794
tv24-040048 tv16-091186 tv24-104395 tv36-130957 tv24-101757 tv37-101115 tv37-101987
""".split())
CHANNELS = ("主动播报", "我问它答", "它问我答")


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2))


def dispositions():
    rows = {}
    for group in ("driving", "social", "vehicle"):
        with (ASSETS / f"review_{group}.tsv").open(encoding="utf-8") as f:
            for row in csv.DictReader(f, delimiter="\t"):
                i = row["line_id"]
                channels = set(filter(None, row["channels"].split("/")))
                if (i in rows or not row["reason"] or row["status"] not in {"existing","used","excluded"}
                        or channels - set(CHANNELS) or bool(channels) == (row["status"] == "excluded")):
                    raise ValueError((group, row))
                rows[i] = dict(**row, group=group)
    if set(rows) != set(tv_dialogue_lines()):
        raise ValueError(("missing/extra",set(rows) ^ set(tv_dialogue_lines())))
    for line_id, row in rows.items():
        if row["status"] != "excluded" and (line_id in ORIGINAL) != (row["status"] == "existing"):
            raise ValueError(("incorrect historical provenance", line_id))
    return rows


def variants(result):
    if result.get("checks"):
        return result["checks"]
    return [result, *result.get("other_turns", [])]


def normalized_transcript(text):
    return re.sub(r"[\s。！？、，,.!?]", "", text or "")


def cases():
    from tv_replay_driving import replay_cases as driving
    from tv_replay_vehicle import replay_cases as vehicle
    from tv_replay_social import replay_cases as social
    from tv_replay_existing import replay_cases as existing
    results = {}
    for fn in (driving, vehicle, social):
        found = fn()
        if set(results) & set(found):
            raise ValueError("duplicate replay IDs")
        results.update(found)
    for line_id, case in existing().items():
        if line_id in results:
            checks = variants(results[line_id]) + variants(case)
            results[line_id] = {**checks[0], "checks": checks}
        else:
            results[line_id] = case
    for line_id, case in results.items():
        card = tv_dialogue_lines()[line_id]
        for check in [case, *variants(case)]:
            if check["channel"] == "主动播报":
                check["utterance_origin"] = "赛况触发"
                continue
            cue = next((t for t in card.turns if t.speaker != card.speaker and t.end_ms <= card.start_ms
                        and normalized_transcript(t.chinese) == normalized_transcript(check.get("utterance"))), None)
            check["utterance_origin"] = "原表前句" if cue else "模拟车手转写"
            if cue:
                check["utterance_source_ms"] = cue.start_ms
    return results


def check_cases(rows, results):
    from asurada.tv_conversation import conversation_phrases
    from asurada.tv_driving_cards import driving_phrases
    from asurada.tv_race_queries import query_phrases
    from asurada.tv_race_radio import race_radio_phrases
    from asurada.tv_vehicle_cards import vehicle_phrases

    for phrases in (conversation_phrases, driving_phrases, vehicle_phrases, query_phrases, race_radio_phrases):
        for line_id, _, _ in phrases():
            if rows[line_id]["status"] == "excluded":
                raise ValueError(("archived card still registered as a race line", line_id))
    missing = {i for i,r in rows.items() if r["status"] != "excluded"} - set(results)
    if missing:
        raise ValueError(("missing replays",sorted(missing)))
    checked_channels = defaultdict(set)
    for i, r in results.items():
        for check in variants(r):
            checked_channels[i].update(check["channel"].split("/"))
            if check.get("prompt_completed"):
                checked_channels[check["prompt_id"]].add("它问我答")
        if rows[i]["status"] == "excluded":
            raise ValueError(("excluded card triggered",i))
        for c in [r, *variants(r)]:
            if not c.get("positive") or not c.get("negative") or c.get("observed_id") != i or not c.get("spoken"):
                raise ValueError(("replay failed",i,c))
    for i, row in rows.items():
        if row["status"] != "excluded" and set(row["channels"].split("/")) - checked_channels[i]:
            raise ValueError(("untested channel",i,row["channels"],checked_channels[i]))
    return results


def check_recordings(rows, pack):
    from asurada.race_voice import RaceVoice
    from phase3_voice_regression import FakeSpeechBackend

    matched = {}
    base_start = FakeSpeechBackend.start
    for lang in ("zh", "ja"):
        voice = RaceVoice(pack, lang)
        exact = set()
        def start(backend, job):
            if job.metadata.get("tv_dialogue_id"):
                route, file, actual = voice.resolve(job)
                if route == "exact" and file is not None:
                    exact.add((job.metadata["tv_dialogue_id"], job.speak_text, actual))
            return base_start(backend, job)
        with patch.object(FakeSpeechBackend, "start", start), patch.object(
                FakeSpeechBackend, "tv_clip_duration", lambda _, words: voice.tv_clip_duration(words), create=True):
            results = cases()
            write_json(AUDIT / f"measured-{lang}.json", results)
            check_cases(rows, results)
        for line_id, result in results.items():
            for check in variants(result):
                reading = check["spoken"] if lang == "zh" else check["japanese"]
                if (line_id, check["spoken"], reading) not in exact:
                    raise ValueError(("race voice did not select this source reading", lang, line_id, reading))
        matched[lang] = sum(len(variants(r)) for r in results.values())
    return matched


def game_reply(frame, words, voices):
    from asurada.interaction import SpeechJob
    from tv_replay_driving import _ask

    job = SpeechJob(**_ask(frame, words, "f125-query"))
    if job.metadata.get("tv_dialogue_id"):
        raise ValueError(("ordinary question incorrectly bound to TV", words, job.action_code))
    readings = {}
    for lang, voice in voices.items():
        route, path, spoken = voice.resolve(job)
        if route != "exact" or not valid_voice_file(path, spoken):
            raise ValueError(("missing game rule recording", words, lang))
        readings[lang] = spoken
    return dict(question=words, action_code=job.action_code, tv_card=None, spoken=readings)


def pit_rule_replay(voices):
    from copy import deepcopy
    from tv_replay_driving import _archive_frame

    state, source = _archive_frame("005915", 97)
    answers = []
    for supplied_limit in (False, True):
        frame = deepcopy(state)
        if supplied_limit:
            frame.raw["pit_speed_limit_kph"] = 80
        for words, code in (("维修区通道为什么要减速", "QUERY_PIT_SPEED_REASON"), ("维修区限速多少", "QUERY_PIT_SPEED_LIMIT")):
            reply = game_reply(frame, words, voices)
            if reply["action_code"] != code:
                raise ValueError(("unexpected pit answer", reply))
            answers.append(dict(source=source, original_speed_kph=frame.player.speed_kph,
                                limit_kph=frame.raw.get("pit_speed_limit_kph"), limit_injected=supplied_limit,
                                **reply))
    write_json(AUDIT / "pit-rule.json", answers)
    return answers


def native_replays(pack):
    from asurada.race_voice import RaceVoice
    from tv_replay_driving import _archive_frame

    voices = {lang: RaceVoice(pack, lang) for lang in ("zh", "ja")}
    pit = pit_rule_replay(voices)
    records = []
    for chunk, line in (("010036", 218), ("005635", 123)):
        state, source = _archive_frame(chunk, line)
        facts = {field:state.raw.get(field) for field in ("forecast_drs_allowed", "drs_open", "drs_fault",
                                                          "ers_deploy_mode", "ers_fault", "marshal_zone_flag")}
        turns = [game_reply(state, q, voices) for q in ("DRS现在能用吗", "DRS打开了吗", "超车模式启动了吗",
                                                         "前面一千五百米有事故吗")]
        records.append(dict(source=source, facts=facts, turns=turns))
    write_json(AUDIT / "game-queries.json", records)
    return pit


def stamp(milliseconds):
    return f"{milliseconds // 60000:02d}:{milliseconds % 60000 / 1000:06.3f}"


def one_line(value):
    return str(value or "").replace("\n"," ").replace("|", "｜")


def wav(pack, lang, reading):
    path = pack / lang / (key(reading) + ".wav")
    if not valid_voice_file(path, reading):
        return None
    with wave.open(str(path)) as f:
        return round(f.getnframes()/f.getframerate(), 3)


def report(rows, results, race, pack):
    counts = Counter(r["status"] for r in rows.values())
    archive = defaultdict(list)
    langs = {}
    for lang, log in race["languages"].items():
        television = [r for r in log["starts"] if r["card"] and r["route"] == "exact"]
        langs[lang] = (len(log["starts"]),len(television),sum(r["end"]=="complete" for r in television),
                       sum(r["end"]=="interrupted" for r in television),len(log["misses"]))
        for r in television:
            if rows[r["card"]]["status"] == "excluded":
                raise ValueError(("excluded but broadcast",r))
            archive[r["card"]].append((lang,r))
    cards = tv_dialogue_lines()
    for i, probe in race["probes"].items():
        if i not in results or rows[i]["status"] == "excluded":
            raise ValueError(("retired card in archive probes", i))
        valid_questions = {v["utterance"] for v in variants(results[i])}
        for turn in (probe, *probe.get("other_turns", [])):
            if turn["question"] not in valid_questions:
                raise ValueError(("obsolete archived utterance", i, turn["question"]))
    with (AUDIT/"excluded.tsv").open("w", newline="") as f:
        writer = csv.writer(f, delimiter="\t")
        writer.writerow(["卡号","集数","日语","中文","本场比赛不适用的原因"])
        for i, card in cards.items():
            if rows[i]["status"] == "excluded":
                writer.writerow([i,card.episode,card.japanese,card.chinese,rows[i]["reason"]])
    prior = json.loads((AUDIT / "prior-race-channels.json").read_text())
    removed = [i for i in prior if rows[i]["status"] == "excluded"]
    with (AUDIT / "withdrawn.tsv").open("w", newline="") as f:
        writer = csv.writer(f, delimiter="\t")
        writer.writerow(["卡号", "原片中文", "上版入口", "本版入口", "F1 25 复核理由"])
        for i, old in prior.items():
            if set(old.split("/")) - set(rows[i]["channels"].split("/")):
                writer.writerow([i, cards[i].chinese, old, rows[i]["channels"] or "仅资料库", rows[i]["reason"]])
    headings = ["# F1 25 比赛台词逐卡核对与回放", "",
                "[本地采集与媒体](README.md#本地采集与媒体)备齐后，从仓库根目录运行 "
                "`PYTHONPATH=asurada-core/src python3 asurada-core/scripts/audit_tv_race_coverage.py --report`，"
                "使用已有逐卡与整场回放结果、中日语音包及原片素材重建本报告。", "",
                "## 结果", "",
                f"已复核 {len(cards)} 张来源卡。上版进入比赛 {len(prior)} 张，本版保留 {len(results)} 张，{len(removed)} 张撤出所有比赛入口；资料库共保留 {counts['excluded']} 张未启用卡。每张原卡及已经采集的前后句均可按编号查回。", "",
                "| 比赛入口 | 上版 | F1 25 复核后 |", "|---|---:|---:|"]
    for lane in CHANNELS:
        match = [r for r in rows.values() if lane in r["channels"]]
        headings.append(f"| {lane} | {sum(lane in old for old in prior.values())} | {len(match)} |")
    headings += ["", "同一张卡可以出现在多个入口。原片的 11 张“推进器启动”全部退回资料库。游戏的 ERS 超车部署有独立的遥测数据，之前按圈号轮换原片卡号的绑定已撤销。", "",
        "第 1 集的「这里并非赛道，请减速。」在原表里只有阿斯拉达这一句。F1 25 只在维修区计时已开始、限速已知且实测超速时用它提醒。玩家问减速的原因或本场限速时走维修区规则问答，原片卡号不会出现在这个回答里。", "",
        "[查看撤出或缩减入口的卡及原因](../../output/tv-race-audit/withdrawn.tsv)", "", "## 怎么看回放","",
        f"第一遍实际运行了 {race['track']} {len(race['laps'])} 圈的比赛语音调度。逐帧沿用归档的赛况与当时策略，由当前版本决定是否开口。输入 {race['frames']:,} 个有效快照，丢弃 {sum(race['discarded'].values())} 个未被时序校验接受的快照。中日分别按所选 WAV 的实际时长推进播放时钟。","",
        "| 语种 | 全部开播 | 其中台词卡开播 | 台词完播 | 台词中断 | 全部缺可用音频 |","|---|---:|---:|---:|---:|---:|"]
    for lang, stats in langs.items():
        headings.append("| " + ("中文" if lang=="zh" else "日语") + " | " + " | ".join(map(str,stats))+" |")
    headings += ["", "连续回放中实际播出的台词如下。比赛计时在发车灯亮时为零。", "",
                 "| 圈 | 比赛计时（秒） | 来源 | 中文开播内容 |", "|---:|---:|---|---|"]
    for event in race["languages"]["zh"]["starts"]:
        if event["card"] and event["route"] == "exact":
            card = event["card"]
            headings.append(f"| {event['lap']} | {event['t']} | [{card}](#{card}) | {one_line(event['spoken'])} |")
    headings += ["",f"另有 {len(race['probes'])} 张问答卡在这场比赛的真实快照上，经注入车手提问命中。记录包含圈数、原日志文件与行号。与连续比赛并行，在独立会话中提问。车手问句为本次注入，部分回合先重放问题或提示，再输入回答。","",
        f"中文和日语各跑一遍逐卡条件回放，分别核对 {race['measured_cases']['zh']} 和 {race['measured_cases']['ja']} 条入口用例，均在预期卡的实际语音任务上查到对应语言的整句 WAV。时间敏感的提醒还用各自的 WAV 时长检查是否来得及播完。","",
        "它问我答有两种起点。争冠问题可以由比赛进展触发，其余追问接在车手先前说的话之后。前问被打断、已过期或换了场次时，后续短答不能接到上一问。卡内列出的相邻对话来自同一段原片；游戏里接到另一集的答句时，会标明两个卡号。","",
        "逐卡条件回放走比赛播报或车手输入入口。表内列出真实进入语音任务的中日词、反例以及当前语音包中对应 WAV 时长。带动态数值的游戏问答会随当帧变化。原声和截图链接指向逐字采集资料，比赛音色来自项目语音包。模拟播放时钟能查开播、完播和打断；真人设备听感另行验收。","",
        f"第 6 圈的维修区快照记录车速 {race['pit_rule'][0]['original_speed_kph']:g} km/h，未记录本场限速。在这个快照问「维修区通道为什么要减速」，实际答「{race['pit_rule'][0]['spoken']['zh']}」。在同一快照补入官方限速 80 km/h 作对照，答「{race['pit_rule'][2]['spoken']['zh']}」。[维修区普通问答逐句记录](../../output/tv-race-audit/pit-rule.json)", "",
        "另回放了第 7 圈和第 5 圈的两帧。前一帧获准使用 DRS，翼片仍关闭；后一帧的许可和开合读数相反。车手问能否使用和是否打开，各自读取对应字段。询问 ERS 超车模式查本车部署模式；询问前方指定距离的事故，依据赛控数据回答可确认的范围。[普通 F1 问答与逐帧读数](../../output/tv-race-audit/game-queries.json)", "",
        "点开每集可看原日文、译文、原表已收录的前后句，以及对应原声和截图。无相邻句的卡保持原样。排除卡逐条写明游戏中缺少的传感器、权限、剧情前提，或无法支持的判断。","",
        "[整场逐次开播、时间和原日志定位](../../output/tv-race-audit/miami.json) · [实录社交问答注入](../../output/tv-race-audit/social-archive.json) · [逐卡正反例明细](../../output/tv-race-audit/cases.json) · [重跑逐卡核对的脚本](../../asurada-core/scripts/audit_tv_race_coverage.py) · [重跑整场的脚本](../../asurada-core/scripts/replay_tv_full_race.py)","",
        "[台词页，按集数和入口查看、听原声](../../output/tv-race-audit/index.html) · [仅看全部排除卡及逐条原因](../../output/tv-race-audit/excluded.tsv)","",
        "## 在游戏里怎么验","",
        "| 时机 | 操作与应答 |","|---|---|",
        "| 发车 | 两车在相邻发车格静止，等第一盏红灯。[第 18 集起跑提醒](#tv18-059462)只有这一扇时间窗。 |",
        "| 进弯 | 在已标出弯名的赛道，前后有余量时接近第一弯；语音必须来得及在转入前结束。[首圈一号弯](#tv02-113808) |",
        "| 追车 | 问「离第一名差多少？」。听到的分秒取当前比赛的官方计时。没有可靠读数时，此卡不应出现。[领跑车差距](#tv30-109478) |",
        "| 车况和进站 | 已确认单轮严重受损时，先听轮位和百分比，再听进站提示。胎损和胎耗混淆时不应触发。[第 28 集进站指示](#tv28-084142) |",
        "| 搭档反问 | 在满足名次、关系和低负荷条件时，超车播报完毕后让电台空出来。它可以问「你想拿冠军吗？」；等它说完，再回答「当然想，我想拿冠军。」。[问题](#tv30-086188) · [回应](#tv36-130957) |",
        "| 冲线 | 赢下比赛后说「是我们两个人一起赢的」。[第 37 集回应](#tv37-101115)有完赛和名次条件；第二名冲线后同一句应得到不同处理。 |","",
        "## 分集清单","",
        "| 集数 | 原表 | 比赛启用 | 仅资料库 |","|---|---:|---:|---:|"]
    details = []
    for ep, review in tv_dialogue_episode_reviews().items():
        items = [c for c in cards.values() if c.episode==ep]
        sub = Counter(rows[c.line_id]["status"] for c in items)
        headings.append(f"| [第 {ep} 集](#ep{ep:02d}) | {len(items)} | {sub['existing'] + sub['used']} | {sub['excluded']} |")
        details.extend(["",f'<a id="ep{ep:02d}"></a>',f"### 第 {ep} 集",""])
        if not items:
            details += [f"原表 0 张。{review.detail}",""]
            continue
        for c in items:
            i = c.line_id
            r = rows[i]
            tag = "仅资料库" if r["status"] == "excluded" else "比赛启用"
            root = f"../../output/asurada-tv-original-dialogue/evidence/{c.evidence_stem}"
            if any(not (REPORT.parent/(root+ext)).is_file() for ext in (".m4a",".jpg")):
                raise FileNotFoundError(c.evidence_stem)
            details += [f'<a id="{i}"></a>',f"**{i}　{tag}**　{r['channels']}　[原声]({root}.m4a) · [截图]({root}.jpg)","",
                        f"{r['reason']}","", "<details><summary>原日文、前后句与回放</summary>",""]
            for t in c.turns:
                anchor = "〔本卡〕" if t.start_ms==c.start_ms else ""
                details += [f"- {stamp(t.start_ms)} {t.speaker}{anchor}　{t.chinese}　／　{t.japanese}"]
            if len(c.turns)==1:
                details.append("- 原表只收录此句。")
            details.append("")
            if i in results:
                for check in variants(results[i]):
                    zh, ja = check["spoken"], check.get("japanese")
                    if not ja:
                        raise ValueError(("missing spoken Japanese", i, check))
                    times = [wav(pack, lang, v) for lang,v in (("zh",zh),("ja",ja))]
                    if None in times:
                        raise ValueError(("missing replay WAV",i,zh,ja))
                    if check.get("prompt_completed"):
                        details.append(f"- 等阿斯拉达先问完「{check['prompt_spoken']}」／「{check['prompt_japanese']}」"
                                       f"（[{check['prompt_id']}](#{check['prompt_id']})）。")
                    if check.get("source_cue_pass"):
                        details.append(f"- 照原片前句说「{check['source_cue']}」也命中了本卡。")
                    clips = [f"[{lang} WAV]({os.path.relpath((pack/lang/(key(v)+'.wav')).resolve(),REPORT.parent)})"
                             for lang,v in (("zh",zh),("ja",ja))]
                    lane = check.get("channel") or r["channels"]
                    cue = one_line(check.get("utterance"))
                    if lane == "主动播报":
                        prompt = f"触发条件「{cue}」" if cue else "赛况自动触发"
                    else:
                        prompt = f"{check['utterance_origin']}「{cue}」" if cue else "赛况自动触发"
                    details.append(f"- {lane} · {prompt} → 「{zh}」／「{ja}」。中日 WAV 各 {times[0]} / {times[1]} 秒。{one_line(check.get('evidence'))} {' · '.join(clips)}")
            if i in archive:
                for lang in ("zh","ja"):
                    hit=[a for l,a in archive[i] if l==lang]
                    if hit:
                        a=hit[0];details.append(f"- {lang} 整场自然开播 {len(hit)} 次，首次在第 {a['lap']} 圈 {a['t']} 秒，{a['file']} 第 {a['line']} 行。")
            if hit := race["probes"].get(i):
                details.append(f"- 真实快照注入提问，第 {hit['lap']} 圈 {hit['t']} 秒，{hit['file']} 第 {hit['line']} 行。「{hit['question']}」→「{hit['spoken']}」。")
            details.extend(["","</details>",""])
    from tv_race_review_page import create_page
    create_page(AUDIT, rows, results, race, pack, variants)
    REPORT.write_text("\n".join(headings+details)+"\n")
    print("cards",dict(counts),"fixture",len(results),"archive",len(archive),"probes",len(race["probes"]),"WAV",langs)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--report", action="store_true", help="Read the completed replay evidence and generate the report")
    p.add_argument("--pack",type=Path,default=Path.home()/".asurada/voice/race-current")
    args=p.parse_args()
    AUDIT.mkdir(parents=True, exist_ok=True)
    rows=dispositions()
    if args.report:
        result=check_cases(rows,json.loads((AUDIT/"cases.json").read_text()))
        measured = check_recordings(rows, args.pack)
        race = json.loads((AUDIT/"miami.json").read_text())
        race["pit_rule"] = native_replays(args.pack)
        race["probes"].update(json.loads((AUDIT/"social-archive.json").read_text()))
        race["measured_cases"] = measured
        report(rows,result,race,args.pack)
        return
    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{
            "ASURADA_PERSONALITY_ENABLED":"1","ASURADA_PERSONALITY_LLM_MODE":"disabled",
            "ASURADA_ATTACK_MODE_STATE_PATH":tmp+"/attack.json","ASURADA_TRAINING_MEMORY_DB":tmp+"/training.db",
            "ASURADA_PIT_EVIDENCE_DB":tmp+"/pit.db","ASURADA_RELATIONSHIP_DB":tmp+"/growth.db"}):
        result=cases()
    write_json(AUDIT/"cases.json",result)
    check_cases(rows,result)
    pairs = {(v["spoken"],v["japanese"]) for r in result.values() for v in variants(r)}
    write_json(AUDIT/"case-phrases.json",[dict(zh=zh,ja=ja) for zh,ja in sorted(pairs)])
    from asurada.tv_race_integration import _selectors
    questions = {i:v["utterance"] for i,r in result.items() for v in variants(r)
                 if "我问它答" in v.get("channel", rows[i]["channels"]) and v.get("utterance") and _selectors(v["utterance"])}
    from asurada.race_voice_catalog import race_query_phrases, tv_reply_phrases
    pairs.update((zh,ja) for _,zh,ja in tv_reply_phrases())
    pairs.update((zh,ja) for _,zh,ja in race_query_phrases())
    write_json(AUDIT/"bound-utterances.json",[dict(zh=zh,ja=ja) for zh,ja in sorted(pairs)])
    write_json(AUDIT/"questions.json",questions)
    print("all enabled source cards replayed",len(result))


if __name__=="__main__":
    main()
