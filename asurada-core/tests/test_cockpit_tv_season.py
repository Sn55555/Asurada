import unittest

from asurada.cockpit_people import PEOPLE, resolve_person
from asurada.cockpit_tv_season import BY_PAIR, EPISODES, RELATIONS, official_episode
from asurada.cockpit_tv_world import world_context


class TVSeasonTests(unittest.TestCase):
    def test_every_episode_is_reachable_through_the_cockpit(self):
        self.assertEqual(set(EPISODES), set(range(1, 38)))
        names = {p.name for p in PEOPLE}
        for n, entry in EPISODES.items():
            q = f"初代TV第{n}集讲了什么"
            with self.subTest(episode=n):
                self.assertFalse(resolve_person({"transcript_text": q}).pending)
                scope, note, lines = world_context(q)
                self.assertEqual(scope, (("ep", n),))
                self.assertEqual(lines, {entry.ja: entry.zh})
                self.assertNotIn(official_episode(n), note)
                self.assertNotRegex(" ".join(lines), r"第[0-9０-９一二三四五六七八九十]+[話集]")
                self.assertLessEqual(entry.people, names)
        self.assertEqual(world_context("第十二集讲了什么")[2], world_context("第１２集讲了什么")[2])

    def test_each_relationship_and_order(self):
        self.assertEqual(len(BY_PAIR), len(RELATIONS))
        for r in RELATIONS:
            for first, second in ((r.a, r.b), (r.b, r.a)):
                q = f"{first}和{second}是什么关系"
                with self.subTest(q=q):
                    self.assertFalse(resolve_person({"transcript_text": q}).pending)
                    self.assertEqual(world_context(q)[2], {r.ja: r.zh})
                    self.assertTrue(set(r.episodes) <= EPISODES.keys())

    def test_pair_followups_and_perspective(self):
        start, _, lines = world_context("兰德尔跟明日香是什么关系")
        self.assertIn("好意", "".join(lines))
        self.assertIn("单方面", "".join(world_context("后来呢", start)[2].values()))
        self.assertEqual(list(world_context("明日香喜欢兰德尔吗")[2].values()), ["没有这方面的记录。"])
        scope = world_context("艾莲娜是谁")[0]
        self.assertIn("贾班", "".join(world_context("她父亲是谁", scope)[2].values()))
        scope = world_context("莉塔是谁")[0]
        self.assertIn("站了起来", "".join(world_context("她后来站起来了吗", scope)[2].values()))
        self.assertIn("前世界冠军", "".join(world_context("初代第十二集那个前世界冠军是谁")[2].values()))
        self.assertFalse(resolve_person({"transcript_text":"初代第十二集那个前世界冠军是谁"}).pending)

    def test_specific_events_and_boundaries(self):
        for q, keyword in [("在秘鲁你为什么唱歌", "循声"), ("我跟加贺怎么认识的", "绑匪"),
                           ("布茨霍尔兹为什么不再听史密斯的", "拒绝"),
                           ("明日香在哪一集认出哥哥", "墨镜")]:
            self.assertIn(keyword, "".join(world_context(q)[2].values()), q)
        start = world_context("初代TV第十二集讲了什么")[0]
        self.assertEqual(world_context("下一集呢", start)[0], (("ep",13),))
        self.assertEqual(world_context("我这圈胎耗如何", start), ((), "", {}))
        self.assertEqual(world_context("我今天在游戏里也抢跑了吗", start), ((), "", {}))
        self.assertEqual(world_context("这场比赛有抢跑吗", start), ((), "", {}))
        self.assertTrue(world_context("你怎么看布茨霍尔兹违抗史密斯的事")[1])
        self.assertFalse(world_context("你怎么看布茨霍尔兹违抗史密斯的事")[2])
        for q in ("第38集讲了什么", "第十一集出现了几盏灯", "OVA里兰德尔结婚了吗"):
            self.assertEqual(list(world_context(q, start)[2].values()), ["没有这方面的记录。"])

    def test_location_correction_then_in_character_recollection(self):
        scope, _, lines = world_context("在壁炉你为什么要唱歌")
        self.assertIn("你说的是秘鲁", next(iter(lines.values())))
        self.assertIn("再告诉我", next(iter(world_context("不是", scope)[2].values())))
        peru, _, lines = world_context("秘鲁", scope)
        self.assertEqual(peru, (("ep", 16),))
        self.assertIn("循声", next(iter(lines.values())))
        self.assertEqual(lines, world_context("我记得你之前在秘鲁唱过歌")[2])
        _, note, lines = world_context("那是第几集", peru)
        self.assertIn("秘鲁第二站", next(iter(lines.values())))
        self.assertNotIn("話", "".join(lines))
        self.assertNotIn("https://", note)

    def test_spoken_memories_follow_the_question_and_keep_the_reviewed_subtitle(self):
        from asurada.tv_dialogue import tv_dialogue_line

        for opening, event, view, reason in (
            ("德国站我怪你让我减速，当时发生了什么？", "接触は回避できなかった", "判断は正しい", "tv34-090050"),
            ("说说在秘鲁学歌，当时发生了什么？", "その音階がプレゼントになるのか", "プレゼントの因果関係", "tv16-043776"),
            ("你在英国拒绝换车，当时发生了什么？", "お断りします", "私の意志", "tv24-042186"),
        ):
            with self.subTest(opening=opening):
                scope, _, lines = world_context(opening)
                self.assertIn(event, "".join(lines))
                second, _, lines = world_context("你当时是怎么想的？", scope)
                self.assertEqual(scope, second)
                self.assertIn(view, "".join(lines))
                third, note, lines = world_context("那你为什么那么做？", second)
                self.assertEqual(scope, third)
                expected = tv_dialogue_line(reason)
                self.assertEqual(lines[expected.japanese], expected.chinese)
                self.assertNotRegex(note, r"第[0-9０-９一二三四五六七八九十]+[話集]|tv\d+|https://")

    def test_spoken_followups_do_not_invent_a_motive_or_confuse_other_topics(self):
        german = world_context("德国那次我们两个起了争执")[0]
        self.assertIn("私も悲しい", "".join(world_context("后来看到我很难过，你当时怎么想？", german)[2]))
        self.assertIn("論理ではない", "".join(world_context("那你为什么也难过？", german)[2]))
        self.assertEqual(list(world_context("你那时是不是恨我？", german)[2].values()), ["没有这方面的记录。"])
        self.assertEqual(world_context("你觉得这圈轮耗怎么样", german), ((), "", {}))
        self.assertNotEqual(world_context("兰德尔是谁？", german)[0], german)
        self.assertEqual(world_context("你觉得现在的天气如何？", german), ((), "", {}))
        peru = world_context("后来在秘鲁我教你唱歌时呢？", german)[0]
        self.assertNotEqual(german, peru)
        self.assertIn("忘れない", "".join(world_context("怎么后来那首歌你还记得？", peru)[2]))
        self.assertNotIn("忘れない", "".join(world_context("你为什么要记下来？", peru)[2]))
        self.assertTrue(world_context("你怎么看这件事？", peru)[2])

    def test_race_result_pronouns_keep_the_same_race(self):
        scope = ()
        for q, zh in (("在哪里拿过世界冠军", "富士冈"), ("那是什么时候", "2015年"),
                      ("是几几年的时候", "2015年"), ("那场比赛的第二名是谁", "新条直辉"),
                      ("第三名", "兰德尔"), ("山田是谁为什么没有音响", "领奖台上没有")):
            scope, _, lines = world_context(q, scope)
            self.assertIn(zh, next(iter(lines.values())))
        self.assertEqual(world_context("这圈我的排名呢", scope), ((), "", {}))
        self.assertIn("新条", next(iter(world_context("这场比赛的第二名是谁", scope)[2].values())))
        self.assertNotIn("兰德尔", "".join(world_context("第三名")[2].values()))

    def test_team_roles_and_followup_on_asuka(self):
        team, _, lines = world_context("回车队的领队是谁")
        self.assertEqual(list(lines.values()), ["你说的是葵车队吗？"])
        self.assertIn("葵今日子", next(iter(world_context("是的", team)[2].values())))
        team = world_context("尖峰车队的定队是谁")[0]
        self.assertIn("车田铁一郎", next(iter(world_context("菅生", team)[2].values())))
        person = world_context("我想去和明日香表白")[0]
        self.assertIn("她的哥哥", next(iter(world_context("还有任何关于他的信息吗", person)[2].values())))

    def test_hayato_asuka_story_tells_events_in_order(self):
        scope, _, lines = world_context("我和明日香是什么关系")
        self.assertIn("青梅竹马", next(iter(lines.values())))
        for word in ("父母", "从小", "起落架", "单挑", "兰德尔自己提出", "主动吻", "抱住"):
            scope, _, lines = world_context("后来呢", scope)
            self.assertIn(word, next(iter(lines.values())))
            self.assertNotRegex(" ".join(lines), r"第[0-9一二三四五六七八九十]+話")

    def test_asuka_story_directions_and_unknown_details(self):
        scope = world_context("我想跟明日香表白")[0]
        for question, fact in (("我喜欢她吗", "你喜欢的是明日香"), ("你觉得她也喜欢我吗", "她主动吻"),
                               ("那是她当面表白过吗", "无法确认"), ("是在几岁第一次见面的", "年纪"),
                               ("她哥哥是谁", "菅生修")):
            scope, _, lines = world_context(question, scope)
            self.assertIn(fact, next(iter(lines.values())))
        self.assertIn("兰德尔也", next(iter(world_context("谁喜欢明日香")[2].values())))
        scope = world_context("我和明日香是什么关系")[0]
        self.assertIn("十六岁", next(iter(world_context("她比我大几岁", scope)[2].values())))
        self.assertIn("长大的人是你", next(iter(world_context("你和明日香是青梅竹马吗")[2].values())))
        self.assertIn("无法确认", next(iter(world_context("我想知道明日香向我表白过吗")[2].values())))
        self.assertNotIn("吻", "".join(world_context("我这圈的车损呢", scope)[2].values()))
        self.assertEqual(world_context("OVA里我和明日香订婚了吗", scope)[2], {"そこまでの記録はない。": "没有这方面的记录。"})
        self.assertNotEqual(world_context("兰德尔和我的关系", scope)[0], scope)

    def test_father_question_does_not_take_over_new_topic_about_praise(self):
        origin = world_context("你先做个自我介绍")[0]
        answers = [next(iter(world_context(q, origin)[2].values())) for q in
                   ("是谁告诉你的", "他都跟你说了什么", "这段时间吗")]
        self.assertEqual(len(set(answers)), 3)
        praise, _, lines = world_context("你什么时候能真正夸我自己", origin)
        self.assertNotEqual(origin, praise)
        self.assertIn("凭自己的技术", next(iter(lines.values())))
