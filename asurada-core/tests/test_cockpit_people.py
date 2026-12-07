import unittest

from asurada.cockpit_people import HINTS, PEOPLE, resolve_person
from asurada.cockpit_tv_world import world_context


def hear(text, *others, segments=(), sounds=None, partial=False, pending=None):
    result = {"transcript_text": text, "status": "recognized_partial" if partial else "recognized",
              "name_sounds": sounds or {}, "candidates": [{"text": text, "segments": segments},
                                                          *({"text": other} for other in others)]}
    return resolve_person(result, pending)


class CockpitPersonTests(unittest.TestCase):
    def test_correcting_an_addressee_and_selecting_a_recorded_driving_candidate(self):
        unsure = hear("我想去东明乡表白")
        self.assertEqual(unsure.line[1], "你说的是明日香吗？")
        self.assertFalse(hear("我想去和明日香表白", pending=unsure.pending).pending)
        self.assertIn("明日香", hear("是的", pending=unsure.pending).question)
        q = "你总是说我的驾驶技术粗糙但你真觉得我拍得好过吗"
        self.assertEqual(hear(q, q.replace("拍得", "开得")).question, q.replace("拍得", "开得"))
        self.assertEqual(hear(q).question, q)

    def test_all_tv_people_and_aliases(self):
        self.assertTrue({"明日香", "莉塔", "艾莲娜", "约翰克里夫"} <= {p.name for p in PEOPLE})
        self.assertNotIn("明翔", HINTS)
        self.assertNotIn("明日祥", HINTS)
        for person in PEOPLE:
            for name in person.aliases:
                with self.subTest(name=name):
                    result = hear(name + "是谁")
                    if name in ("舒马赫", "修马赫"):
                        result = hear("是", pending=result.pending)
                    self.assertEqual(result.line, person.biography)

    def test_two_confirmed_mishears_and_answer(self):
        for misheard in ("明翔是谁", "明日祥是谁"):
            result = hear(misheard)
            self.assertEqual(result.line, ("あすかのことか？", "你说的是明日香吗？"))
            answer = hear("对", pending=result.pending)
            self.assertIn("老板代理", answer.line[1])
            self.assertEqual(answer.question, "明日香是谁")

    def test_alternatives_and_confidence(self):
        result = hear("信条直挥是谁", "新条直辉是谁")
        self.assertEqual(result.line[1], "你说的是新条直辉吗？")
        self.assertEqual(hear("加贺是谁", "大友是谁").status, "confirm")
        self.assertEqual(hear("嘉和是谁", segments=[{"text":"嘉和","confidence":.94,
                                                  "alternatives":["加贺"]}]).line[1], "你说的是加贺吗？")
        for confidence in (0., .29):
            self.assertEqual(hear("兰德尔是谁", segments=[{"text":"兰德尔","confidence":confidence}]).status, "confirm")
        self.assertEqual(hear("加贺是谁", partial=True).status, "confirm")

    def test_phonetic_candidate_never_silently_replaces_name(self):
        result = hear("车田铁衣郎是谁", sounds={"衣":"yi", "一":"yi", "郎":"lang"})
        self.assertEqual(result.line[1], "你说的是车田铁一郎吗？")

    def test_live_randoll_repair_and_unintelligible_followup(self):
        uncertain = hear("安德尔是谁", segments=[{"text":"安德尔","confidence":.401}])
        self.assertEqual(uncertain.pending.proposed.name, "兰德尔")
        self.assertEqual(hear("兰德尔", pending=uncertain.pending).question, "兰德尔是谁")
        def follow(text, segments=(), pending=None):
            return resolve_person({"transcript_text":text, "candidates":[{"text":text, "segments":segments}]},
                                  pending, "兰德尔是谁")
        unclear_relation = follow("和你夜宵有什么关系", [{"text":"和你夜宵有什么","confidence":.02,
                                            "alternatives":["他和你元宵有什么"]}])
        self.assertEqual(unclear_relation.line[1], "你问的是兰德尔和谁的关系？")
        identified = follow("明日香", pending=unclear_relation.pending)
        self.assertIn("好意", "".join(world_context(identified.question)[2]))
        restated = follow("我说男的和明日香是什么关系")
        self.assertEqual(restated.pending.proposed.name, "兰德尔")
        self.assertEqual(follow("对", pending=restated.pending).question, "兰德尔和明日香是什么关系")
        debris = follow("男的东明女生", [{"text":"男的东明女生","confidence":.052,
                                  "alternatives":["男的东明医生"]}])
        self.assertEqual(debris.status, "unclear")

    def test_correction_rejection_and_unrelated_interruption(self):
        pending = hear("明翔是谁").pending
        self.assertEqual(hear("不是，是菅生修", pending=pending).question, "菅生修是谁")
        retry = hear("不是", pending=pending)
        self.assertEqual(retry.status, "repeat")
        self.assertIsNone(retry.pending.proposed)
        self.assertIn("葵车队", hear("新条直辉", pending=retry.pending).line[1])
        self.assertEqual(hear("对", "不对", pending=pending).status, "confirm")
        self.assertEqual(hear("那她是谁", pending=pending).status, "confirm")
        self.assertEqual(hear("燃油够吗", pending=pending).status, "ordinary")
        self.assertEqual(hear("算了", pending=pending).status, "cancelled")

    def test_unknown_and_competing_alternates(self):
        unknown = hear("张小雨是谁")
        self.assertEqual(unknown.status, "repeat")
        self.assertEqual(hear("张小雨", pending=unknown.pending).status, "unlisted")
        self.assertEqual(hear("F1的迈克尔舒马赫是谁").status, "unlisted")
        self.assertEqual(hear("你能告诉我张小雨是谁吗").status, "repeat")
        self.assertEqual(hear("小李是谁", "日吉明是谁", "大友是谁").status, "repeat")
        self.assertEqual(hear("她是谁").status, "repeat")
        followup = resolve_person({"transcript_text": "那她是谁"}, previous_question="明日香是谁")
        self.assertIn("老板代理", followup.line[1])

    def test_confirmed_relationship_retains_other_person(self):
        result = hear("明日祥跟菅生修是什么关系", "明日香跟菅生修是什么关系")
        self.assertEqual(result.pending.proposed.name, "明日香")
        answer = hear("是", pending=result.pending)
        self.assertIsNone(answer.line)
        self.assertEqual(answer.question, "明日香跟菅生修是什么关系")
        self.assertIn("菅生修はあすかの兄だ。", world_context(answer.question)[2])
        result = hear("明日祥跟加贺是什么关系", "明日香跟加贺是什么关系", "明日祥跟大友是什么关系")
        result = hear("是", pending=result.pending)
        self.assertEqual(result.line[1], "你说的是加贺吗？")
        result = hear("不是，是大友", pending=result.pending)
        self.assertEqual(result.question, "明日香跟大友让二是什么关系")

    def test_unambiguous_race_and_followups(self):
        for query in ("现在燃油够吗", "我前面的车手是谁", "我爸是谁", "介绍一下轮胎状态"):
            self.assertEqual(hear(query).status, "ordinary")
        self.assertEqual(world_context("F1的迈克尔舒马赫是谁"), ((), "", {}))
        self.assertIn("スミスは", "".join(world_context("你还记得史密斯吗")[2]))
        topics = world_context("海涅尔是谁")[0]
        self.assertIn("ハイネルは", "".join(world_context("那他在哪支车队？", topics)[2]))

if __name__ == "__main__":
    unittest.main()
