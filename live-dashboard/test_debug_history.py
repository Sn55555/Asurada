import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from debug_history import DebugHistory, SCHEMA
from debug_trace import model_board


class DebugEvidenceTest(unittest.TestCase):
    def test_late_receipt_tracks_origin_across_rotation_and_partial_write(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            history = DebugHistory(root)
            db = history.connect()
            self.addCleanup(db.close)
            db.executescript(SCHEMA)
            current = root / 'session_log.jsonl'

            def frame(n, receipts):
                return dict(session_uid='r', session_epoch=1, source_timestamp_ms=n, raw={'frame_identifier':n},
                            decision_record={'decision_id':str(n)}, debug={'speech_submission':{
                                'event':{'submission_id':'s'+str(n)}, 'receipts':receipts}})

            current.write_text(json.dumps(frame(10, []))+'\n')
            history.scan(db,current)
            current.rename(root / 'session_log.20261129_000000.jsonl')
            receipt={'session_uid':'r','session_epoch':1,'submission_id':'s11','decision_id':'11',
                     'lifecycle':{'event':{'event_type':'start','snapshot_binding_id':'snap:r:10',
                                'speak_text':'燃油紧张','metadata':{'race_voice_spoken':'燃料が厳しい。'}}}}
            current.write_text(json.dumps(frame(11,[receipt])))
            history.scan(db,current)
            self.assertEqual(len(history.timeline(db,'r:1')),1)
            with current.open('a') as stream:
                stream.write('\n')
            history.scan(db,current)
            history.scan(db,current)
            result=history.events(db,'r:1','start',0)['items'][0]
            self.assertEqual((result['game'],result['receipt_game'],result['text']),(10,11,'燃料が厳しい。'))
            self.assertEqual(history.frame(db,result['origin'])['frame'],10)

    def test_current_model_recent_score_and_arbiter_input_are_distinct(self):
        record={'session_uid':'r','session_epoch':1,'decision_record':{'snapshot_id':'here'}}
        binding={'session_uid':'r','epoch':1,'snapshot_id':'before','source_timestamp_ms':1}
        inputs={'model_admission':{'models':{'ers_risk':{'mode':'observe'},'rear_pressure':{'mode':'active'}}},
                'background_observations':{'latest':{'binding':binding,'results':{'ers_risk':{
                    'model':'ers_risk','enabled':True,'score':0}}},'inflight':True,
                    'running_model':dict(binding,model='ers_risk')},
                'sidecar_scores':{'rivals':{'rear_pressure':{'model':'rear_pressure','enabled':True,'score':50}}},
                'model_candidates':[{'code':'DEFEND_WINDOW','source_model':'strategy_action_model'}]}
        models={m['name']:m for m in model_board(record,inputs)['models']}
        self.assertEqual((models['ers_risk']['status'],models['ers_risk']['origin'],models['ers_risk']['roles']),
                         ('running','observation',[]))
        self.assertEqual(models['strategy_action']['roles'],['候选进入仲裁'])
        self.assertEqual(models['rear_pressure']['roles'],['评分进入仲裁'])
        record['session_epoch']=2
        self.assertIsNone(next(m for m in model_board(record,inputs)['models'] if m['name']=='ers_risk')['origin'])
