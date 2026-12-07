from pathlib import Path
import sys
import unittest

from asurada.cockpit_asuka_story import FIRST_MEETING, MOMENTS
from asurada.cockpit_background import narrative_context, standing_background
from asurada.cockpit_people import PEOPLE
from asurada.cockpit_persona import ORIGINS
from asurada.cockpit_spoken_scenes import scene_evidence
from asurada.cockpit_tv_season import EPISODES, RELATIONS
from asurada.cockpit_tv_world import world_context

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from cockpit_qa import LIVE_POSITION, retained_history


class CockpitBackgroundTests(unittest.TestCase):
    def test_all_reviewed_people_events_and_dialogue_share_one_background(self):
        background = standing_background()
        records = [ORIGINS, *(p.biography[0] for p in PEOPLE), *(r.ja for r in RELATIONS),
                   *(e.ja for e in EPISODES.values()), *(ja for _, ja, _ in MOMENTS.values())]
        for scene in ("peru", "transfer", "germany"):
            records.extend(ja for _, _, (ja, _) in scene_evidence(scene))
        for record in records:
            with self.subTest(record=record):
                self.assertIn(record, background)

    def test_followup_and_compound_relationships_can_be_narrated(self):
        scope, note, lines = narrative_context("明日香和她哥哥在英国遇到了什么事？")
        self.assertIn("起落架", note)
        self.assertFalse(lines)
        scope, note, lines = narrative_context("那后来在浦和，她是怎么送我重返赛场的？", scope)
        self.assertIn("主动吻", note)
        self.assertFalse(lines)
        _, note, lines = narrative_context("菅生修为什么要化名？他和布茨霍尔兹是什么关系？", scope)
        self.assertIn("曾是队友", note)
        self.assertFalse(lines)

    def test_boundaries_stay_with_recorded_facts(self):
        for q in ("我第一次见明日香时具体几岁？", "当时我几岁认识明日香？"):
            self.assertEqual(narrative_context(q)[2], dict([FIRST_MEETING]))
        for q in ("德国站我责怪你，你当时说减速是为了什么？", "日本决赛的第三名是谁？",
                  "第38集讲了什么？", "OVA里我和明日香订婚了吗？"):
            self.assertTrue(narrative_context(q)[2], q)
            self.assertEqual(narrative_context(q)[2], world_context(q)[2], q)
        self.assertEqual(narrative_context("我今天在游戏里也是第三名吗？"), ((), "", {}))
        for q in ("我今天在游戏里也是第三名吗？", "这圈排名呢？", "我现在排第几？"):
            self.assertRegex(q, LIVE_POSITION)

    def test_history_keeps_complete_recent_permitted_exchanges_within_budget(self):
        def exchange(q, who=None):
            return ([{"role": "user", "content": q}, {"role": "assistant", "content": "了解。"}],
                    who, (), ())
        current = {"driver": "hayato"}
        old = exchange("old")
        revoked = exchange("private", {"driver": "other"})
        recent = exchange("new", current)
        self.assertEqual(retained_history([old, revoked, recent], current, 50), recent[0])
        self.assertEqual(retained_history([old, revoked, recent], current, 1000), old[0] + recent[0])
        self.assertFalse(retained_history([recent], current, 2))
