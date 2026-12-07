"""Resolve historical radio takes from indexed receipts and the recorded voice pack."""
import ast
from array import array
from collections import defaultdict
import hashlib
import json
import re
import wave
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
ASSETS = REPO / 'asurada-core/src/asurada/voice_assets'
SPAIN = '10846730721346302119:0'
VOICE_LOG = re.compile(r"^voice_first_frame_ms=(\d+) caption=(.+)$")


class DebugAudio:
    def __init__(self, history):
        self.history = history
        self.active_pack = Path.home() / '.asurada/voice/race-current'

    @staticmethod
    def presentation_times(path, first, last):
        by_caption = defaultdict(list)
        if path.is_file():
            with path.open(errors='replace') as stream:
                for line in stream:
                    match = VOICE_LOG.match(line)
                    if match and first <= int(match[1]) <= last:
                        try:
                            by_caption[ast.literal_eval(match[2])].append(int(match[1]))
                        except (TypeError, ValueError, SyntaxError):
                            continue
        return by_caption

    def packs(self):
        result = defaultdict(set)
        active = self.active_pack.resolve()
        if active.is_dir():
            result[active.name].add(active)
        for entry in (REPO / 'output').glob('*/*/catalog.json'):
            root = entry.parent
            if (root / 'ja').is_dir():
                result[root.name].add(root.resolve())
        return result

    @staticmethod
    def clip_timing(path):
        try:
            with wave.open(str(path)) as wav:
                rate = wav.getframerate()
                count = wav.getnframes()
                if wav.getnchannels()!=1 or wav.getsampwidth()!=2 or rate<=0 or count<rate*.2:
                    return None
                samples = array('h',wav.readframes(min(count,rate*2)))
                voiced = next((n for n,x in enumerate(samples) if abs(x)>327),0)
                return count*1000/rate, voiced*1000/rate
        except (OSError, EOFError, wave.Error):
            return None

    def asset(self, packs, race, meta):
        if meta.get('race_voice_language') != 'ja' or not meta.get('race_voice_spoken'):
            return None
        route = meta.get('race_voice_route')
        if route == 'drs_synthesized':
            return ASSETS / 'drs-start-ja.wav'
        if route in ('generate', 'dialogue_cache'):
            # Old open answers can stream multiple chunks or use a different cache key.
            return None
        name = hashlib.sha256(re.sub(r'\s+', '',meta['race_voice_spoken']).encode()).hexdigest() + '.wav'
        if race == SPAIN:
            roots = [REPO / 'output/miami-attack-instructions/race-voice']
        else:
            roots = packs.get(meta.get('race_voice_pack'), ())
        found = []
        for root in sorted(roots):
            path = root / 'ja' / name
            if path.is_file():
                found.append(path)
        # Multiple archived packs can have the same name. Accept only identical copies.
        if len(found) > 1 and len({hashlib.sha256(path.read_bytes()).digest() for path in found}) != 1:
            return None
        return found[0] if found else None

    def event(self, db, row):
        info = json.loads(row['info'])
        _, record = self.history.record(db,row['receipt'])
        if record is None:
            return None
        speech = (record.get('debug') or {}).get('speech_submission') or {}
        for receipt in speech.get('receipts') or []:
            lifecycle = receipt.get('lifecycle') or {}
            for key in ('event','completed_output','cancelled_output'):
                event = lifecycle.get(key) or {}
                if (event.get('event_type'),event.get('output_session_id'),event.get('output_event_id')) == (
                        row['kind'],info.get('output_session'),info.get('output')):
                    return event
        return None

    def timeline(self, db, race):
        bounds = db.execute('SELECT min(stamp),max(stamp) FROM frames WHERE race=?',(race,)).fetchone()
        if bounds[0] is None:
            return dict(cues=[],missing=0,matched=0)
        first,last = bounds
        times = self.presentation_times(self.history.root / 'speech-audible.log',first-500,last+500)
        packs = self.packs()
        rows = db.execute("""SELECT id,info,receipt,kind FROM events WHERE race=?
                             AND kind IN ('start','cancel','failed') ORDER BY id""",(race,))
        cues, endings, seen, timings = [], {}, set(), {}
        missing = matched = 0
        for row in rows:
            event = self.event(db,row)
            if not event:
                continue
            meta = event.get('metadata') or {}
            stamp = meta.get('radio_event_ms')
            if not isinstance(stamp,(int,float)):
                continue
            identity = (event.get('output_session_id'),event.get('output_event_id'))
            if row['kind'] != 'start':
                if identity not in endings or stamp < endings[identity]:
                    endings[identity] = stamp
                continue
            if identity in seen or not first-500 <= stamp <= last+500:
                continue
            seen.add(identity)
            if meta.get('race_voice_language') != 'ja':
                continue
            asset = self.asset(packs,race,meta)
            if asset and asset not in timings:
                timings[asset] = self.clip_timing(asset)
            timing = timings.get(asset)
            if not timing:
                missing += 1
                continue
            duration, leading = timing
            caption = meta.get('race_voice_caption') or event.get('speak_text') or ''
            candidates = [n for n in times.get(caption,()) if -35 <= n-stamp <= 350]
            offset = 0
            if len(candidates) == 1:
                stamp = candidates[0]
                offset = leading
                matched += 1
            cues.append(dict(id=row['id'],start=stamp,end=stamp+duration-offset,offset=offset,caption=caption,
                             text=meta['race_voice_spoken'],identity=identity))
        cues.sort(key=lambda item:item['start'])
        for cue,following in zip(cues,cues[1:]+[None]):
            cancel = endings.get(cue.pop('identity'))
            if cancel is not None and cancel >= cue['start']:
                cue['end'] = min(cue['end'],cancel)
            if following is not None:
                cue['end'] = min(cue['end'],following['start'])
        return dict(cues=[cue for cue in cues if cue['end']>cue['start']],missing=missing,matched=matched)

    def clip(self, db, cue_id):
        row = db.execute("SELECT id,info,receipt,kind,race FROM events WHERE id=? AND kind='start'",(cue_id,)).fetchone()
        if row is None:
            return None
        event = self.event(db,row)
        return self.asset(self.packs(),row['race'],event.get('metadata') or {}) if event else None
