"""Resolve short dashboard follow-ups against the specific subject just discussed."""
import re

from .cockpit_people import compact, named_in
from .tv_dialogue import tv_dialogue_line


FINAL_YEAR = ("2015年、日本の最終戦だ。", "是2015年的日本最终战。")
FINAL_SECOND = ("日本の決勝で二位に入ったのは新条直輝だ。", "日本决赛的第二名是新条直辉。")
FINAL_THIRD = ("日本の決勝で三位に入ったのはランドルだ。", "日本决赛的第三名是兰德尔。")


def recorded(card):
    line = tv_dialogue_line(card)
    return line.japanese, line.chinese


def cockpit_fact(question, previous):
    q = compact(question)
    if re.search(r"OVA|续作|续集|第[零〇一二三四五六七八九十百\d]+[集话話]|哪一?集", q, re.I):
        return None
    topic = next((v[1] for v in previous if isinstance(v, tuple) and v[0] == "cockpit_fact"), "")
    def answer(subject, ja, zh):
        return (("cockpit_fact", subject),), "君に直接答える。確認済みの内容と問いの対象を守る。", {ja: zh}

    if re.fullmatch(r"哈喽|哈啰|你好|嗨|hello", q, re.I):
        return answer("", "聞こえている、ハヤト。", "听得见，隼人。")
    if re.fullmatch(r"我(?:今天|好像|有点|有些|有一点)*(?:感冒了|不太舒服|不舒服)", q):
        return answer("unwell", "そうか、ハヤト。休みたければ、レースの話はあとにしよう。", "这样啊，隼人。你想休息的话，比赛的事可以晚点再聊。")
    if topic == "unwell" and re.fullmatch(r"谢谢(?:你|了)?|多谢", q):
        return answer("", "どういたしまして、ハヤト。", "不用谢，隼人。")
    # The year is the tenth championship (official glossary). At the Japanese
    # final, Shinjo names his place at 18:46 and the podium is visible at 19:42.
    final = re.search(r"(?:首次|第一次|拿过|拿到|夺得|哪里拿过|哪年拿的).{0,5}世界冠军|日本(?:站|最终战|决赛).{0,12}(?:第.{1,2}名|亚军|季军|冠军|哪年)", q)
    if topic == "japan_final" and re.search(r"年度|总积分|赛季排名|积分榜", q):
        return answer(topic, "確認できるのは日本決勝の着順だ。年間のポイント順位は別に確かめる必要がある。", "我能确认的是日本决赛的完赛名次。年度积分排名需要另外核实。")
    if final and "世界冠军" in q and any(person.name != "风见隼人" for person in named_in(q)):
        return answer("", "そのドライバーが世界王者になった記録は、ここでは確認できない。", "我在这里无法确认这位车手成为世界冠军的记录。")
    follow_result = re.fullmatch(r"(?:那|这|是|在|最后|场比赛|次|一场|当时|的|世界冠军)*(?:什么时[候间]|哪一?年|几几年|哪一天|[第]?[123一二三]名|[冠亚季]军)(?:的时候|是谁|是哪个|来着|拿的|呢|啊|吗)*", q)
    if final or (topic == "japan_final" and follow_result):
        key = "japan_final"
        if re.search(r"哪一天", q):
            return answer(key, "日付までは確認できない。", "具体是哪一天，我还无法确认。")
        if re.search(r"哪一?年|几几年|什么时", q):
            return answer(key, *FINAL_YEAR)
        if re.search(r"[二2]名|亚军", q):
            return answer(key, *FINAL_SECOND)
        if re.search(r"[三3]名|季军", q):
            return answer(key, *FINAL_THIRD)
        return answer(key, "日本最終戦の富士岡だ。君はそこで初めて世界チャンピオンになった。", "是在日本最终战的富士冈。你在那里第一次成为世界冠军。")
    if topic == "japan_final" and re.search(r"山田", q):
        return answer(topic, "あの表彰台に山田というドライバーはいない。三位はランドルだ。", "那场的领奖台上没有叫山田的车手。第三名是兰德尔。")
    if re.search(r"夺冠.{0,7}(?:觉得|认为).{0,3}(?:会是|是)谁", q):
        return answer("", "どのレースの優勝者のことだ、ハヤト？", "隼人，你问的是哪场比赛的冠军？")

    yes = re.fullmatch(r"对|是|是的|没错|对的|就是|嗯", q)
    no = re.fullmatch(r"不是|不对|错了|不是那个", q)
    if topic in {"check_aoi", "check_gsx"} and no:
        return answer("", "どの名前だったか、もう一度教えてくれ。", "你指的是哪个名字？再告诉我一次。")
    bare_leader = re.fullmatch(r"(?:那|他们|的)*(?:领队|监督|负责人|老板)(?:是谁|呢)", q)
    if re.search(r"车队.{0,5}(?:领队|定队|顶队|监督|负责人|老板)|(?:哪位|谁).{0,4}(?:车队领队|车队监督)", q) or bare_leader or topic == "check_aoi" and yes:
        if re.search(r"(?:奎|魁|蝰|回)车队", q):
            return answer("check_aoi", "アオイのチームのことか？", "你说的是葵车队吗？")
        if "葵" in q or topic == "check_aoi" and yes or topic == "aoi" and bare_leader:
            return answer("aoi", "アオイのオーナーは葵今日子だ。", "葵车队的老板是葵今日子。")
        if re.search(r"菅生|我们(?:的)?车队", q) or topic == "sugo" and bare_leader:
            return answer("sugo", "スゴウの監督は車田鉄一郎だ。", "菅生车队的监督是车田铁一郎。")
        return answer("which_team", "どのチームの責任者のことだ？ チーム名をもう一度頼む。", "你问哪支车队的负责人？请再说一次队名。")
    if topic == "which_team" and re.fullmatch(r"(?:菅生|葵)(?:车队)?", q):
        return cockpit_fact(q.replace("车队", "") + "车队的领队是谁", ())

    if re.search(r"不肯从(?:CSS|GSS|CSX)里?出来", q, re.I):
        return answer("check_gsx", "G.S.Xから新しいマシンに移る時のことか？", "你说的是把我从 G.S.X 移到新车那次吗？")
    if topic == "check_gsx" and yes or re.search(r"不肯从GSX里?出来", q, re.I):
        return answer("transfer", *recorded("tv24-051050"))
    if re.search(r"原来的你|还是你(?:吗|吧)|还是(?:原来|以前)那个你", q):
        return answer("transfer", "そうだ。G.S.Xから新しい車体に移ったのは、君と走ってきた私だ。", "对。从 G.S.X 移进新车体的，还是一路陪你跑过来的我。")
    if re.fullmatch(r"(?:那|阿斯拉达)?你(?:会|能)(?:不会|不能)?唱歌(?:吗|么|啊)?", q):
        return answer("song", "歌ったことはある。ペルーで君が教えてくれた歌だ。", "我唱过。在秘鲁，是你教我的那首歌。")
    if topic == "song" and re.search(r"不能这么跟我讲|不能跟我说", q):
        return answer("song", "歌のことか、それとも別の話か？", "你指的是唱歌，还是别的事？")

    if re.search(r"自我介绍|你(?:知道)?你?自己是什么|^你是谁$", q):
        return answer("origin", "私はアスラーダ。君の父、風見広之が造ったサイバーシステムだ。ハヤト、ドライバーは君だ。", "我是阿斯拉达。你的父亲风见广之造了我这套智能系统。隼人，车手是你。")
    if topic == "origin":
        if re.search(r"谁告诉你", q):
            return answer(topic, "君の父が私を造った。誰にそのことを教わったかまでは分からない。", "是你父亲造了我。至于谁把这件事告诉我的，我无法确定。")
        if re.search(r"跟你说|对你说", q):
            return answer(topic, "その時の広之の言葉は、私の記録にはない。", "我没有广之当时对我说过什么的记录。")
        if re.fullmatch(r"(?:那|是|在|他说的|你们说话的)*(?:这段时间|什么时候|哪段时间|哪一年)(?:的事|说的|吗|呢|啊)*", q):
            return answer(topic, "そんな会話があったかも、その時期も確認できない。", "那段谈话是否发生过、是什么时候，我都无法确认。")
    if re.search(r"(?:想|打算|准备|该不该|如何|怎么|要不要)(?:去|当面|直接|亲口|和|跟|向|对|找|给)*(?:菅生)?明日香(?:当面|亲口|正式)?(?:表白|告白)|(?:想|打算|准备|如何|怎么)(?:当面|直接)?(?:表白|告白)(?:给|对象是)?明日香", q):
        return answer("asuka", "あすかには君自身の言葉で伝えるといい、ハヤト。", "隼人，用你自己的话告诉明日香就好。")
    if topic == "asuka" and re.search(r"关于[他她]|[他她].{0,3}(?:信息|资料)|多说.{0,3}[他她]", q):
        return answer("asuka", "あすかはスゴウのオーナー代理だ。兄は菅生修だ。", "明日香是菅生车队的老板代理。她的哥哥是菅生修。")
    if re.search(r"生过我的气|对我生过气|你(?:会|曾经).{0,4}生气", q):
        return answer("offence", "新しいマシンに移る話をした時、私は君に「それは私に対する侮辱と判断する」と言った。", "谈到换车时，我对你说过「我判断那是对我的侮辱」。")
    if topic == "offence" and re.search(r"不愿意承认|不肯承认", q):
        return answer(topic, "あの時、私は「堪え難い屈辱だ」とまで言った。それは認めよう。", "那时候我甚至说过「真是难以忍受的侮辱」。这点我承认。")
    if topic == "offence" and re.search(r"嘴.{0,3}硬", q):
        return answer(topic, "もう少し素直に言え、ということか、ハヤト？", "隼人，你是说，要我再坦率一点吗？")
    if re.search(r"(?:真正夸我|觉得我开得好过)", q):
        return answer("japan_final", *recorded("tv37-101115"))
    if re.search(r"(?:会|能).{0,4}教我.{0,6}(?:开好赛车|开赛车|驾驶)", q):
        return answer("coaching", "教えよう。走行データが届いたら、君がどこでブレーキをかけ、どこで加速したか、一つのコーナーから見ていこう。", "可以。拿到行车数据后，我们先看一个弯，看看你在哪里刹车、在哪里开始加速。")
    return None
