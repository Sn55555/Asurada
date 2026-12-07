"""Incremental, read-only JSONL reader for the cockpit. SQLite stores offsets and radio links."""
import json
import logging
import os
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path

from debug_trace import frame_detail, model_board, receipt_events

SCHEMA = """
CREATE TABLE IF NOT EXISTS files(ino INTEGER PRIMARY KEY, name TEXT, pos INTEGER NOT NULL, prefix BLOB);
CREATE TABLE IF NOT EXISTS frames(id INTEGER PRIMARY KEY, ino INTEGER, pos INTEGER, race TEXT, stamp INTEGER,
 game INTEGER, lap INTEGER, lap_ms INTEGER, segment TEXT, track TEXT, sid TEXT, decision TEXT, code TEXT);
CREATE INDEX IF NOT EXISTS offsets ON frames(ino,pos);
CREATE INDEX IF NOT EXISTS timeline ON frames(race,stamp,id);
CREATE INDEX IF NOT EXISTS submission ON frames(race,sid);
CREATE INDEX IF NOT EXISTS gameframe ON frames(race,game);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, race TEXT, receipt INTEGER, origin INTEGER,
 kind TEXT, info TEXT);
CREATE INDEX IF NOT EXISTS by_origin ON events(origin);
CREATE INDEX IF NOT EXISTS by_receipt ON events(receipt);
CREATE INDEX IF NOT EXISTS by_kind ON events(race,kind,id);
CREATE TABLE IF NOT EXISTS observations(race TEXT, snapshot TEXT, reported INTEGER, PRIMARY KEY(race,snapshot));
"""


class DebugHistory:
    def __init__(self, directory):
        self.root = Path(directory)
        self.path = self.root / '.cockpit-debug-v1.sqlite3'
        self.worker = None
        self.lock = threading.Lock()
        self.indexing = True
        self.error = None

    def connect(self):
        db = sqlite3.connect(self.path, timeout=4)
        db.row_factory = sqlite3.Row
        return db

    def start(self):
        with self.lock:
            if self.worker and self.worker.is_alive():
                return
            with closing(self.connect()) as db:
                db.execute('PRAGMA journal_mode=WAL')
                db.executescript(SCHEMA)
            self.worker = threading.Thread(target=self.follow, daemon=True, name='cockpit-debug-index')
            self.worker.start()

    @staticmethod
    def owner(db, event):
        row = db.execute('SELECT id,game,decision FROM frames WHERE race=? AND sid=?',
                         (event['race'], event['sid'])).fetchone()
        bound = event['bound']
        if row and (not event['decision'] or event['decision'] == row['decision']) and (bound is None or row['game'] == bound):
            # A tagged external snapshot cannot be assigned to the current submission.
            if bound is not None or not event.get('binding'):
                return row['id']
        if bound is not None:
            rows = db.execute('SELECT id FROM frames WHERE race=? AND game=? LIMIT 2',(event['race'],bound)).fetchall()
            if len(rows) == 1:
                return rows[0][0]
        return None

    def scan(self, db, path):
        try:
            fp = path.open('rb')
        except FileNotFoundError:
            return
        with fp, db:
            stat = os.fstat(fp.fileno())
            old = db.execute('SELECT * FROM files WHERE ino=?',(stat.st_ino,)).fetchone()
            if old and old['name'] != path.name:
                db.execute('UPDATE files SET name=? WHERE ino=?',(path.name,stat.st_ino))
            prefix = fp.read(200)
            if old and (stat.st_size < old['pos'] or not prefix.startswith(old['prefix'] or b'')):
                ids = 'SELECT id FROM frames WHERE ino=?'
                db.execute('DELETE FROM observations WHERE reported IN ('+ids+')',(stat.st_ino,))
                db.execute('DELETE FROM events WHERE receipt IN ('+ids+')',(stat.st_ino,))
                db.execute('UPDATE events SET origin=NULL WHERE origin IN ('+ids+')',(stat.st_ino,))
                db.execute('DELETE FROM frames WHERE ino=?',(stat.st_ino,))
                old = None
            pos = old['pos'] if old else 0
            if pos == stat.st_size:
                return
            fp.seek(pos)
            while fp.tell() < stat.st_size:
                pos = fp.tell()
                line = fp.readline()
                if not line.endswith(b'\n'):
                    break
                pos = fp.tell()
                try:
                    record = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if not isinstance(record,dict) or record.get('source_timestamp_ms') is None:
                    continue
                race = str(record.get('session_uid'))+':'+str(record.get('session_epoch',0))
                raw, debug = record.get('raw') or {}, record.get('debug') or {}
                sub = ((debug.get('speech_submission') or {}).get('event') or {}).get('submission_id')
                action = (((debug.get('arbiter_v2') or {}).get('output') or {}).get('final_voice_action') or {}).get('code')
                fid = db.execute('INSERT INTO frames(ino,pos,race,stamp,game,lap,lap_ms,segment,track,sid,decision,code) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                    (stat.st_ino,pos-len(line),race,record['source_timestamp_ms'],raw.get('frame_identifier'),record.get('lap_number'),
                     raw.get('current_lap_time_ms'),(debug.get('context') or {}).get('track_segment'),record.get('track'),sub,
                     (record.get('decision_record') or {}).get('decision_id'),action)).lastrowid
                inputs = (debug.get('arbiter_v2') or {}).get('input') or {}
                latest = (inputs.get('background_observations') or {}).get('latest') or {}
                binding = latest.get('binding') or {}
                if (binding.get('snapshot_id') and str(binding.get('session_uid'))+':'+str(binding.get('epoch')) == race):
                    db.execute('INSERT OR IGNORE INTO observations VALUES(?,?,?)',(race,binding['snapshot_id'],fid))
                for ev in receipt_events(record):
                    origin = self.owner(db,ev)
                    db.execute('INSERT INTO events(race,receipt,origin,kind,info) VALUES(?,?,?,?,?)',
                               (ev['race'],fid,origin,ev['kind'],json.dumps(ev,ensure_ascii=False,separators=(',',':'))))
            db.execute('INSERT OR REPLACE INTO files VALUES(?,?,?,?)',(stat.st_ino,path.name,pos,prefix))

    def follow(self):
        with closing(self.connect()) as db:
            current = self.root / 'session_log.jsonl'
            directory_stamp = None
            while True:
                try:
                    self.scan(db,current)
                    stamp = self.root.stat().st_mtime_ns
                    if stamp != directory_stamp:
                        # Snapshot writers also replace files here. Skip already indexed archives.
                        known = {r['name']:(r['ino'],r['pos']) for r in db.execute('SELECT ino,name,pos FROM files')}
                        for path in sorted(self.root.glob('session_log.*.jsonl')):
                            stat = path.stat()
                            if known.get(path.name) == (stat.st_ino,stat.st_size):
                                continue
                            self.scan(db,path)
                            self.scan(db,current)
                        with db:
                            for row in db.execute('SELECT id,info FROM events WHERE origin IS NULL').fetchall():
                                owner = self.owner(db,json.loads(row['info']))
                                if owner:
                                    db.execute('UPDATE events SET origin=? WHERE id=?',(owner,row['id']))
                        directory_stamp = stamp
                    self.indexing = False
                    self.error = None
                    # Tail the active file frequently. Rediscover rotated archives even across downtime.
                    for _ in range(24):
                        self.scan(db,current)
                        time.sleep(.2)
                except (OSError, ValueError, sqlite3.Error) as exc:
                    self.error = str(exc)
                    logging.exception('Cockpit debug index')
                    time.sleep(1)

    def summary(self, db):
        rows = db.execute('SELECT race,track,count(*) n,min(stamp) first,max(stamp) last,count(distinct lap) laps FROM frames GROUP BY race ORDER BY last DESC')
        return dict(races=[dict(row) for row in rows], indexing=self.indexing, error=self.error)

    def timeline(self, db, race):
        rows = db.execute('SELECT id,stamp,lap,segment,game FROM frames WHERE race=? ORDER BY stamp,id',(race,))
        return [tuple(r) for r in rows]

    def events(self, db, race, kind, offset, newest=False):
        # Show confirmed attack holds only for the attack decision itself.
        clauses = {'start':"e.kind='start'", 'withheld':"e.kind IN ('withheld','suppress','suppressed','cancel','failed')",
                   'all':'1'}
        if kind == 'withheld':
            clauses[kind] += " AND (e.kind!='withheld' OR f.code IS NOT 'NONE')"
        query = """SELECT e.id,e.origin,e.receipt,e.kind,e.info,r.game receipt_game,r.lap receipt_lap,r.lap_ms receipt_ms,
            f.game,f.lap,f.lap_ms,f.code FROM events e JOIN frames r ON r.id=e.receipt
            LEFT JOIN frames f ON f.id=e.origin WHERE e.race=?
            AND (e.kind!='withheld' OR json_extract(e.info,'$.code') IS NOT 'ATTACK_WINDOW' OR f.code='ATTACK_WINDOW') AND """
        order = 'r.stamp DESC,e.id DESC' if newest else 'r.stamp,e.id'
        rows = db.execute(query+clauses.get(kind,clauses['start'])+' ORDER BY '+order+' LIMIT 61 OFFSET ?',(race,offset))
        result=[]
        for row in rows:
            item=dict(row); info=json.loads(item.pop('info'));item.update(text=info['text'],reason=info['reason'])
            result.append(item)
        return dict(items=result[:60],more=len(result)>60)

    def record(self, db, fid):
        row = db.execute('SELECT f.*,s.name FROM frames f JOIN files s USING(ino) WHERE f.id=?',(fid,)).fetchone()
        if not row:
            return None, None
        path = self.root / row['name']
        try:
            fp = path.open('rb')
        except FileNotFoundError:
            fp = None
        if fp and os.fstat(fp.fileno()).st_ino != row['ino']:
            fp.close()
            fp = None
        if fp is None and path.name == 'session_log.jsonl':
            # Rotation may precede the background catalogue refresh.
            for archive in sorted(self.root.glob('session_log.*.jsonl'),reverse=True):
                try:
                    if archive.stat().st_ino == row['ino']:
                        fp = archive.open('rb')
                        break
                except FileNotFoundError:
                    continue
        if fp is None:
            return None, None
        with fp:
            if os.fstat(fp.fileno()).st_ino != row['ino']:
                return None, None
            fp.seek(row['pos'])
            record = json.loads(fp.readline())
        if record.get('source_timestamp_ms') != row['stamp'] or str(record.get('session_uid'))+':'+str(record.get('session_epoch',0)) != row['race']:
            return None, None
        return row, record

    def frame(self, db, fid, replay=True):
        row, record = self.record(db, fid)
        if not row:
            return None
        frame=frame_detail(record)
        frame.update(id=fid,race=row['race'])
        previous = db.execute('SELECT id FROM frames WHERE race=? AND (stamp,id)<(?,?) ORDER BY stamp DESC,id DESC LIMIT 1',
                              (row['race'],row['stamp'],fid)).fetchone()
        frame['changes'] = []
        if previous:
            _, prior = self.record(db,previous[0])
            if prior:
                old = {m['name']:m for m in frame_detail(prior)['board']['models']}
                frame['changes'] = [m['name'] for m in frame['board']['models'] if m['name'] not in old or
                                    any(m[k]!=old[m['name']][k] for k in ('status','mode','roles'))]
        if replay and frame['snapshot']:
            later = db.execute('SELECT reported FROM observations WHERE race=? AND snapshot=?',
                               (row['race'],frame['snapshot'])).fetchone()
            if later:
                report, result = self.record(db,later[0])
                if result:
                    inputs = ((result.get('debug') or {}).get('arbiter_v2') or {}).get('input') or {}
                    lane = inputs.get('background_observations') or {}
                    if (((lane.get('latest') or {}).get('binding') or {}).get('snapshot_id') == frame['snapshot']):
                        observation = model_board(dict(record, debug={}), {'background_observations':lane})
                        frame['input_results'] = {'reported':report['game'],'results':{
                            m['name']:m['evidence'] for m in observation['models'] if m['evidence']}}
        events=db.execute("""SELECT e.*,r.game receipt_game,r.lap receipt_lap,r.lap_ms receipt_ms,r.stamp receipt_stamp,
                                f.game origin_game FROM events e JOIN frames r ON e.receipt=r.id
                                LEFT JOIN frames f ON f.id=e.origin WHERE e.origin=? OR e.receipt=? ORDER BY r.stamp,e.id""",(fid,fid))
        frame['events']=[dict(json.loads(e['info']), **{k:e[k] for k in
             ('id','origin','receipt','receipt_game','receipt_lap','receipt_ms','receipt_stamp','origin_game')}) for e in events]
        return frame

    def request(self, route, args):
        self.start()
        with closing(self.connect()) as db:
            if route=='races':
                return self.summary(db)
            if route=='timeline':
                return self.timeline(db,args.get('race',''))
            if route=='events':
                return self.events(db,args.get('race',''),args.get('kind'),max(0,int(args.get('offset',0))),args.get('newest')=='1')
            if route=='frame':
                return self.frame(db,int(args['id']))
            if route=='live':
                row=db.execute('SELECT id,race,stamp FROM frames WHERE ino=? ORDER BY pos DESC LIMIT 1',
                               ((self.root/'session_log.jsonl').stat().st_ino,)).fetchone()
                if row and 0 <= time.time()*1000-row['stamp'] <= 2500:
                    return self.frame(db,row['id'],replay=False)
                return {'waiting':True}
        return None
