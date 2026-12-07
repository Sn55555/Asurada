"""First TV-series facts for bilingual cockpit dialogue.

Sources: https://www.cyber-formula.net/tv/team/
https://www.sunrise-world.net/titles/pickup_126.php
https://www.cyber-formula.net/tv/episode/01/ through /04/ (episodes 1–37).
"""
import re
from asurada.cockpit_conversation_facts import cockpit_fact
from asurada.cockpit_people import PEOPLE, named_in, real_driver_question
from asurada.cockpit_tv_lookup import season_context

TV_WORLD = """初代TVの世界。サイバーフォーミュラではドライバーが車載AIの助けを受けてレースを走る。私はスゴウアスラーダのナビで、君はドライバーの風見ハヤトだ。原作の関係や出来事は下記の資料に従う。人物の呼称と出来事の順序を守る。実際のプレイヤーの戦績は別の記録で確かめる。"""

FINAL_CAR_CHANGE = ("スーパーアスラーダはまだ修理中だった。日本の最終戦はG.S.Xで出て、浦和で私をスーパーアスラーダに移した。", "超级阿斯拉达还在维修。日本最终战先用 G.S.X 起跑，到浦和才把我移到超级阿斯拉达。")
FINAL_WIN = ("富士岡のトルネードバンクで君が新条を抜き、最年少の世界チャンピオンになった。", "你在富士冈的龙卷风弯超越了新条，成为最年轻的世界冠军。")

# Chinese voice input includes regional names and the usual ASR spellings.
GLOSSARY = (
    (r"世界观|高智能方程式|霹雳赛车|闪电霹雳车|サイバーフォーミュラ|车载AI", (
        ("サイバーフォーミュラは、ドライバーが車載のサイバーシステムと組んで走るレースだ。", "高智能方程式是车手与车载智能系统搭档参赛的赛车运动。"),
        ("私たちのチームはスゴウアスラーダだ。", "我们属于菅生阿斯拉达车队。"))),
    (r"我爸|我妈|我父亲|我母亲|风见|風見|広之|广之|纯子|純子|史密斯|斯密斯|スミス|军事", (
        ("風見広之は君の父で、私の開発者だ。", "风见广之是你父亲，也是我的开发者。"),
        ("君の母は風見純子だ。", "你母亲是风见纯子。"),
        ("君の父は私の軍事利用を恐れ、ひそかに日本へ運ぼうとしてスミスに殺された。", "你父亲担心我被用于军事，想秘密把我送往日本，因此被史密斯杀害。"),
        ("父の死の事情を君に話したのは菅生修だ。", "把你父亲遇害的经过告诉你的是菅生修。"))),
    (r"菅生|明日香|あすか|シューマッハ|舒马赫|修马赫|修馬赫|骑士车手|奈特", (
        ("あすかはスゴウのオーナー代理だ。チームの仲間として君を支えてきた。", "明日香代理菅生车队老板的职务，一直作为队友支持你。"),
        ("菅生修はあすかの兄だ。", "菅生修是明日香的哥哥。"),
        ("修は君を守るため、ナイト・シューマッハを名乗った。", "为了保护你，修用了奈特·舒马赫这个化名。"),
        ("菅生幸二郎はあすかと修の父で、スゴウのオーナーだ。", "菅生幸二郎是明日香和修的父亲，也是车队老板。"))),
    (r"领队|监督|维修|机械师|技师|(?:车队|队友).{0,4}(?:成员|都有谁|有谁|有哪些)|车田|車田|城之[内內]|牧伸介|角良平", (
        ("監督は車田鉄一郎だ。", "车队监督是车田铁一郎。"),
        ("チーフメカニックは城之内みきだ。角良平もメカニックだ。", "首席机械师是城之内美琪，角良平也是机械师。"),
        ("スゴウのコンピューター担当は牧伸介だ。", "菅生车队负责计算机的是牧伸介。"))),
    (r"(?:哪些|哪几个).{0,4}(?:劲敌|对手)|(?:劲敌|对手).{0,4}(?:有谁|都有谁)|新[条條]|[兰蘭]德[尔爾]|ランドル|加[贺賀]|葵今日子|草赛", (
        ("新条直輝はアオイフォーミュラのドライバーで、君のライバルだ。", "新条直辉是葵车队的车手，也是你的对手。"),
        ("加賀は草レースで君に駆け引きを教えた。", "加贺在非正式比赛中教过你如何与对手周旋。"),
        ("葵今日子が新設したアオイZIPに加わったのは、ブリード加賀だ。", "加入葵今日子新组建的葵 ZIP 车队的是布里德·加贺。"),
        ("ランドルは君と同じ十四歳のライバルで、あすかに好意を寄せている。", "兰德尔是和你同为十四岁的对手，喜欢明日香。"))),
    (r"日吉|第一次登记|当初.{0,6}(认|识)|最初.{0,6}车手|声纹|角膜|驾驶资格|富士[冈岡]", (
        ("最初にG.S.Xで登録された君の声紋と角膜のパターンで識別した。", "我凭最初在 G.S.X 登记的声纹和角膜特征识别了你。"),
        ("登録の解除には一週間かかる。富士岡では日吉に代わって君が出場した。", "解除登记需要一星期，富士冈那场由你代替原车手日吉出赛。"))),
    (r"大友|ニセコ|二世[谷古]|德国.{0,5}(事故|碰撞|第九站)", (
        ("ニセコで雨を読んだのは大友だ。君は彼を信じ、私の反対を押し切って雨タイヤに替えた。", "在二世谷预判下雨的是大友。你相信了他，坚持换上雨胎，当时我反对。"),
        ("ドイツでは、大友が自分のサイバーシステムを切っていた。君と接触し、クラッシュした。", "德国站，大友关掉了自己的智能系统，与你发生接触后撞车。"),
        ("君は私の指示を疑った。後で大友自身が、君にも私にも責任はないと話した。", "当时你怀疑过我的指示。后来大友亲口说，你和我都没有责任。"))),
    (r"英国.{0,4}(车库|首胜)|风见家的车库|新车体|换.{0,3}车[体身]|车[体身]?.{0,3}换了|原来的你|超级阿斯拉达|スーパーアスラーダ|初胜|首胜|第一次.{0,4}(冠军|赢)", (
        ("カナダでG.S.Xが大破した後、英国の風見家のガレージで君の父が残した新しい車体を見つけた。", "G.S.X 在加拿大严重损毁后，我们在英国风见家的车库找到了你父亲留下的新车体。"),
        ("新しい車体に移されたのは、G.S.Xで君と走ってきた私だ。", "移到新车体里的，依然是在 G.S.X 上陪你比赛的我。"),
        ("君が世界グランプリで初めて優勝したのは、英国の第5戦だ。", "你第一次夺得世界大奖赛分站冠军是在第五站英国站。"))),
    (r"最终战|最終戦|最后一站|总决赛|世界冠军|日本决赛|浦和|两[台辆]车|トルネードバンク|龙卷风弯", (
        FINAL_CAR_CHANGE, FINAL_WIN)),
)

_PLAYER = re.compile(r"遥测|仪表|玩家|实赛|实况|游戏里|游戏中|我的存档|这一圈|这圈|本圈|(?:现在|当前|刚才).{0,5}(?:油量|燃油|胎耗|轮胎|车损|前车)|F1\s*25", re.I)
_FOLLOWUP = re.compile(r"那|后来|然后|所以|[他她]|为什么|在哪|哪[个一]|叫什么|谁|怎么|再说|还记得|两[台辆]")
_REFLECTION = re.compile(r"你觉得|你的看法|你怎么看|你会.{0,3}(难过|生气|担心|相信)|换作你")
_LOOKUP = re.compile(r"谁|什么|怎么|为什|哪|多少|何时|吗|呢|[？?]|是不是|记得|认识|解释|说说|介绍|讲讲|告诉我|后来|然后|(?:那|当)时")
_UNKNOWN = "そこまでの記録はない。"

def world_context(question, previous=()):
    if _PLAYER.search(question) or real_driver_question(question):
        return (), "", {}
    final_podium = ("cockpit_fact", "japan_final") in previous and re.fullmatch(r"这场比赛的?(?:第[一二三123]名|[冠亚季]军)(?:是谁|呢)?[？?。]?", question)
    if re.search(r"本场|这场比赛", question) and not final_podium and not re.search(r"动漫|动画|原作|初代|第.+[集话話]", question):
        return (), "", {}
    bounded = cockpit_fact(question, previous)
    if bounded is not None:
        return bounded
    prior_people = [PEOPLE[i - len(GLOSSARY)].name for i in previous if isinstance(i, int) and i >= len(GLOSSARY)]
    season = season_context(question, previous, prior_people)
    if season is not None:
        scope, note, lines = season
        spoken_memory = any(isinstance(item, tuple) and item[0] in {"spoken_scene", "asuka_story"} for item in scope)
        if _REFLECTION.search(question) and not spoken_memory and any(ja != _UNKNOWN for ja in lines) and ("clarify_scene", 16) not in scope:
            return scope, note, {}
        return season
    groups = tuple(i for i, (alias, _) in enumerate(GLOSSARY) if re.search(alias, question, re.I))
    people = named_in(question)
    groups += tuple(len(GLOSSARY) + i for i, person in enumerate(PEOPLE) if person in people)
    if not groups and previous and _FOLLOWUP.match(question):
        groups = tuple(i for i in previous if isinstance(i, int))
    explicit = re.search(r"动画|动漫|原作|剧情|初代TV", question, re.I)
    if not groups and not explicit:
        return (), "", {}
    facts = dict(pair for i in groups for pair in
                 (GLOSSARY[i][1] if i < len(GLOSSARY) else (PEOPLE[i - len(GLOSSARY)].biography,)))
    if FINAL_CAR_CHANGE[0] in facts:
        # Both facts describe the Japanese final. Distinguish the cars from the finish.
        cars = re.search(r"两[台部辆]|[换換]车|换了车|哪[辆台]|修[理好]|维修|起[步跑]|浦和|半路|中途", question)
        finish = re.search(r"冠军|夺冠|超[过越]|赢了谁|终点|最后一弯|龙卷风弯", question)
        if cars and not finish:
            facts.pop(FINAL_WIN[0], None)
        elif finish and not cars:
            facts.pop(FINAL_CAR_CHANGE[0], None)
    note = "初代TVの資料。相手はハヤト、話し手はアスラーダ。質問の対象・理由に合う事実だけを選ぶ。該当する記録がなければそう答える。\n" + "\n".join(f"{zh} ／ {ja}" for ja, zh in facts.items())
    # Opinion and roleplay remain free-form; biographical lookups may speak only sourced facts.
    lookup = _LOOKUP.search(question) and not _REFLECTION.search(question)
    lines = {**facts, _UNKNOWN: "没有这方面的记录。"} if lookup else {}
    return groups, note, lines
