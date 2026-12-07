"""Hayato and Asuka in the original TV season, from the navigator's perspective."""
import re

from .cockpit_tv_season import BY_PAIR


PAIR = frozenset(("风见隼人", "明日香"))
RELATION = BY_PAIR[PAIR]

# In story order. Sources for the voyage, aircraft, duel and Spanish bet:
# https://www.cyber-formula.net/tv/episode/01/ through /04/.
# Primary scene checks (local TV cut): 14 07:49, 33 10:50 and 12:09,
# 36 21:22, 37 17:44–17:53. Hayato's feelings are also in Sunrise's TV cast
# profile. In the final, Asuka's words at 13:56 are not a cockpit transmission.
MOMENTS = {
    "voyage": ("船上|船で|坐船|乘船|去美国|美国途中|交心|心事|各自.{0,3}担心",
               "アメリカへ向かう船で、君は連絡の取れないご両親を、あすかは行方の分からない兄の修を心配して、お互いに打ち明けた。",
               "乘船去美国时，你说起联系不上的父母，明日香说起下落不明的哥哥修。你们把各自的担心告诉了对方。"),
    "childhood": ("青梅竹马|从小|小时候|看穿|看出我|怎么认识|怎么熟|为什么.{0,4}(?:懂我|了解我)",
                  "あすかは君の幼なじみだ。君がご両親のことを気にしていた夜も、幼なじみの考えていることならすぐ分かると君に言った。",
                  "你和明日香从小就认识。那晚你惦记父母，她对你说，青梅竹马在想什么，她一下就能看出来。"),
    "plane": ("英国|飞机|客机|起落架|迫降",
              "英国では、あすかと修の乗った旅客機で車輪が下りなかった。私のレーダーサテライトをハッチに当てようと言ったのは君だ。二人の乗った機は着陸できた。",
              "在英国，明日香和修乘坐的客机放不下起落架。是你提议用我的雷达卫星击中舱门，那架飞机成功着陆了。"),
    "duel": ("单挑|挑战|嫉妒|吃醋|初遇兰德尔|为什么.{0,6}(?:较量|决斗)",
             "ランドルがサイバーフォーミュラを軽く見た時、あすかは言い返した。後に君とあすかの信頼を目の当たりにした彼は、君に一騎打ちを申し込んだ。",
             "兰德尔看轻高智能方程式时，明日香当面反驳了他。后来他亲眼见到你和她有多信任彼此，就向你提出了单挑。"),
    "spain": ("西班牙|打赌|赌约|赌注|拿.{0,5}吻|初吻|答应.{0,4}赌",
              "スペインで、勝てばあすかにキスをもらうと言い出したのはランドルだ。あすかは君に、絶対に彼に勝ってほしいと頼んだ。勝ったのは君だ。",
              "在西班牙，是兰德尔自己提出赢了要明日香的吻。明日香来找你，要你一定赢过他。那场是你赢了。"),
    "urawa": ("浦和|吻了|亲了|谁.{0,5}(?:亲|吻)|接吻|主动.{0,4}(?:亲|吻)|换车",
              "浦和で私を新しい車体に移した後、君がヘルメットをかぶる前に、あすかの方から君にキスした。それから君はレースに戻った。",
              "在浦和，我换好车体，你还没戴上头盔，明日香就主动吻了你。之后你回到了比赛里。"),
    "finish": ("富士冈|终点|冲线|拥抱|抱住|夺冠|赛后",
               "富士岡で君が世界チャンピオンになった後、あすかは君のところへ駆け寄った。君は泣いているあすかを抱きとめた。",
               "你在富士冈成为世界冠军后，明日香跑向你。她流着眼泪，你伸手抱住了她。"),
}

FIRST_MEETING = ("君たちは子どもの頃からの知り合いだ。初めて会った場所や年齢までは分からない。",
                 "你们从小就认识。第一次见面的地点和年纪，我无法确认。")
DEBUT_AGES = ("君が世界グランプリに初めて出た年、君は十四歳、あすかは十六歳だった。",
              "你第一次参加世界大奖赛的那一年，你十四岁，明日香十六岁。")
SPANISH_HEART_RATE = ("あの時、君の心拍数は一・二倍に跳ね上がった。私がそう言うと、君は余計なお世話だと返した。",
                      "那时你的心率一下升到了原来的 1.2 倍。我刚说出来，你就回我一句「多管闲事」。")


def relationship_story(text, previous, people, prior_people):
    pair_scope = ("pair", RELATION.a, RELATION.b)
    last = next((item[1] for item in previous if isinstance(item, tuple) and item[0] == "asuka_story"), None)
    active = pair_scope in previous or ("cockpit_fact", "asuka") in previous or set(prior_people) == {"明日香"}
    explicit = "明日香" in people
    if not (explicit or active):
        return None

    def reply(key, ja, zh):
        return (pair_scope, ("asuka_story", key)), ((ja, zh),)

    def moment(key):
        return reply(key, *MOMENTS[key][1:])

    if re.search(r"(?:你[和跟]|[和跟]你|你也?喜欢)(?:菅生)?明日香|明日香[和跟]你", text) and re.search(r"关系|喜欢|从小|青梅竹马", text):
        return reply("overview", "あすかはスゴウの仲間だ。あすかと子どもの頃から一緒だったのは君だ、ハヤト。",
                     "明日香是菅生车队的伙伴。隼人，从小就和她一起长大的人是你。")
    if people - PAIR:
        # A named third party starts their own relationship lookup unless the
        # driver is specifically pursuing the duel or bet involving Randoll.
        if people - PAIR != {"兰德尔"} or not re.search(r"赌|单挑|挑战|西班牙|初吻", text):
            return None
    family = re.search(r"(?:她|明日香)的?(哥哥|爸爸|父亲)(?:是谁|叫什么|呢)", text)
    if family:
        relative = "菅生修" if family[1] == "哥哥" else "菅生幸二郎"
        record = BY_PAIR[frozenset(("明日香", relative))]
        return (("pair", record.a, record.b),), ((record.ja, record.zh),)
    if re.search(r"初吻.{0,6}(?:给了谁|是谁|给了我|给了兰德尔)|谁.{0,4}(?:夺走|抢走).{0,5}初吻", text):
        return reply("urawa", "スペインであすかは君にファーストキスの話をした。浦和で君にキスしたのもあすかだ。それが初めてだったかまでは分からない。",
                     "在西班牙，明日香跟你提起过初吻。后来在浦和吻你的也是她。那是不是她的初吻，我无法确认。")
    if re.search(r"(?:谁|什么人)(?:也|都)?(?:喜欢|暗恋)明日香", text):
        return reply("overview", "君はあすかに想いを寄せていた。ランドルも彼女に惹かれた。",
                     "你喜欢明日香，兰德尔也对她动了心。")
    if re.search(r"(?:明日香|她)(?:也|到底|当时|那时|最|是不是|真的)*(?:喜不喜欢|喜欢|暗恋|爱)过?(?:我|风见隼人|隼人|谁)(?:吗|呢|啊|吧|么|呀)*$|她对我.{0,4}(?:感情|感觉|意思|好感)|^那她呢$", text):
        return reply("urawa", "あすかも君に想いを寄せていた。浦和で君を送り出す時、自分から君にキスしたのはあすかだ。",
                     "明日香也喜欢你。浦和送你重返赛场时，是她主动吻了你。")
    if re.search(r"(?:我|隼人)(?:当时|是不是|到底|曾经|也|以前|真的)*(?:喜不喜欢|喜欢|暗恋|爱)(?:过|上|的是)?(?:明日香|她|谁)(?:吗|呢|啊|吧|么|呀)*$", text):
        return reply("overview", "君が想いを寄せていたのはあすかだ、ハヤト。", "隼人，你喜欢的是明日香。")
    if re.search(r"场边|祈祷|默念|心里说|独白", text):
        return reply("finish", "あの時、私は君とコースを走っていた。あすかが心の中で言ったことまでは聞こえない。ゴールでは、あすかが君に駆け寄ってきた。",
                     "那时我和你正在赛道上。我听不见明日香的心里话。到了终点，她朝你跑了过来。")
    if re.search(r"(?:几岁|多大).{0,7}(?:认识|遇见|见到)|(?:初次|头一回|第一次)(?:见面|认识|相遇|见到?.{0,8}(?:几岁|多大|哪儿|哪里))|在哪[里儿]?认识|(?:哪天|哪一年|什么时候).{0,5}认识", text):
        return reply("overview", *FIRST_MEETING)
    # Ages in the official TV team roster, not ages at first meeting.
    if re.search(r"大我几岁|比我大|比我小|差几岁|同[龄岁]|出道时.{0,6}(?:几岁|多大)|她那时多大", text):
        return reply("overview", *DEBUT_AGES)
    if re.search(r"谁先.{0,4}(?:喜欢|动心)|婚约|订婚|结婚|女朋友|正式交往|在一起了吗|当面.{0,5}(?:告白|表白|说喜欢)|(?:表白|告白)过|什么时候.{0,4}(?:交往|开始喜欢)", text):
        return reply("urawa", "浦和であすかが自分から君にキスしたことは覚えている。二人が約束を交わした日や言葉までは分からない。",
                     "我记得明日香在浦和主动吻了你。至于你们哪天约定过什么、当面说过哪些话，我无法确认。")
    if last == "spain" and re.search(r"心率|心跳|紧张|你看出什么", text):
        return reply("spain", *SPANISH_HEART_RATE)
    if last in MOMENTS and re.fullmatch(r"(?:那|所以|当时)*(?:你怎么知道的?|你怎么确定的?|谁主动的?|我(?:当时)?(?:怎么回应她|怎么做的)|她(?:当时)?做了什么)(?:呢|啊)?", text):
        return moment(last)
    if re.fullmatch(r"(?:那|再|可)?(?:后来|然后|接下来|之后)(?:呢|怎么样了|发生了什么|还有呢)?|还有呢|再说一件|再举个例子", text) and active:
        keys = list(MOMENTS)
        idx = keys.index(last) + 1 if last in keys else 0
        if idx < len(keys):
            return moment(keys[idx])
        return reply("finish", "私が話せるのは、富士岡で君とあすかが抱き合ったところまでだ。",
                     "我能讲到的，是富士冈终点你和明日香抱在一起的那一幕。")
    if explicit or re.search(r"她|我们|当时|那次|那场|那天|后来|船上|浦和|西班牙|终点|青梅竹马|客机", text):
        for key, (pattern, _, _) in MOMENTS.items():
            if re.search(pattern, text):
                return moment(key)
    if re.search(r"(?:我们|我和她|她和我|我跟她|她跟我|明日香).{0,10}(?:故事|背景|感情经历|经历过什么|怎么走到一起|一路.{0,3}过来)|^(?:从头|最初|起初)(?:说起|呢|说说)?$", text):
        return moment("voyage")
    if re.search(r"(?:我们|我和她|她和我|我跟她|她跟我|明日香).{0,9}(?:什么关系|只.{0,3}队友|只是朋友)", text):
        if people <= PAIR and not re.search(r"阿斯拉达|你和|你跟|和你|跟你|[爸妈兄妹姐弟]|和谁|跟谁", text):
            return reply("overview", RELATION.ja, RELATION.zh)
    return None
