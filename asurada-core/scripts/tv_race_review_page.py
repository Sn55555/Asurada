"""Add the race evidence to the collected dialogue cards without loading a season of media at once."""

from html import escape
import json
import os
from pathlib import Path
import re

from asurada.race_voice_catalog import key


def create_page(output, rows, results, race, pack, variants):
    source = (output.parent / "asurada-tv-original-dialogue/index.html").read_text()
    chunks = re.findall(r"<article>(.*?)</article>", source, re.S)
    natural = {r["card"] for language in race["languages"].values() for r in language["starts"]
               if r["card"] and r["route"] == "exact"}
    prior_channels = json.loads((output / "prior-race-channels.json").read_text())
    cards = []
    for html in chunks:
        match = re.search(r'evidence/(tv\d{2}-\d+)', html)
        line_id = match[1]
        row = rows[line_id]
        status = "仅资料库" if row["status"] == "excluded" else "比赛启用"
        original = html.replace('"evidence/', '"../asurada-tv-original-dialogue/evidence/')
        evidence = []
        for v in variants(results[line_id]) if line_id in results else []:
            wording = v["spoken"]
            clips = " · ".join(
                f'<a href="{escape(os.path.relpath((pack/lang/(key(text)+".wav")).resolve(),output))}">{lang} 比赛音</a>'
                for lang,text in (("zh",wording),("ja",v["japanese"])))
            prior = (f'阿斯拉达先问「{escape(v["prompt_spoken"])}」<br>' if v.get("prompt_completed") else "")
            origin = v["utterance_origin"]
            utterance = (escape(origin + "「" + v["utterance"] + "」") if v.get("utterance") else escape(origin))
            different_question = v.get("rejected_question") or v.get("counter_utterance")
            negative = f'<br>同场改问「{escape(different_question)}」，这句不应答。' if different_question else ""
            evidence.append(f'<li>{prior}{utterance} → <b>{escape(wording)}</b><br>'
                            f'<span lang="ja">{escape(v["japanese"])}</span><br>{clips}<br>{escape(v["evidence"])}{negative}</li>')
        if line_id in natural:
            evidence.append("<li>在连续比赛的真实快照上自然开播。</li>")
        if hit := race["probes"].get(line_id):
            evidence.append(f'<li>真实快照注入车手问句，第 {hit["lap"]} 圈 {hit["t"]} 秒。'
                            f'「{escape(hit["question"])}」 → 「{escape(hit["spoken"])}」</li>')
        former = prior_channels.get(line_id, "")
        change = f'<p>上版入口：{escape(former)}</p>' if former and former != row["channels"] else ""
        card_info = f'<p><b>{status}　{escape(row["channels"])}</b>　{line_id}</p>{change}<p>{escape(row["reason"])}</p>'
        trace = "<details><summary>游戏问答与回放记录</summary><ul>" + "".join(evidence) + "</ul></details>" if evidence else ""
        cards.append(dict(id=line_id, episode=int(line_id[2:4]), status=status, channels=row["channels"],
                          withdrawn=line_id in prior_channels and not row["channels"],
                          html="<article>"+card_info+original+trace+"</article>"))
    if {c["id"] for c in cards} != set(rows) or len(cards) != len(rows):
        raise ValueError("source page and ledger have different IDs")
    style = source.split("<style>",1)[1].split("</style>",1)[0]
    page = '''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>阿斯拉达比赛台词逐卡核验</title><link rel="icon" href="data:,"><style>STYLE
fieldset {margin:1rem 0;border:0;padding:0;display:flex;align-items:center;flex-wrap:wrap;gap:.65rem}
select,input,button {font:inherit;padding:.4rem .55rem} article details {margin:1em 0} details li{margin:.6rem 0}
</style><main><h1>阿斯拉达比赛台词逐卡核验</h1>
<fieldset aria-label="查找台词"><label>集数 <select id="episode"><option value="">全部</option></select></label>
<label>状态 <select id="status"><option value="">全部</option><option>比赛启用</option><option>仅资料库</option><option>本版撤回</option></select></label>
<label>入口 <select id="lane"><option value="">全部</option><option>主动播报</option><option>我问它答</option><option>它问我答</option></select></label>
<label>搜索 <input id="query" type="search" placeholder="台词或卡号"></label></fieldset>
<p id="summary" aria-live="polite"></p><div id="list"></div><nav aria-label="翻页"><button id="previous">上一页</button><button id="next">下一页</button></nav></main>
<script type="application/json" id="cards">DATA</script><script>
const cards = JSON.parse(document.querySelector('#cards').textContent);
const byId = id => document.getElementById(id);
const episode = byId('episode'), statusMenu = byId('status'), lane = byId('lane'), query = byId('query');
for(let ep=1;ep<=37;ep++) episode.add(new Option('第 '+ep+' 集',String(ep)));
let pageNumber=0;
function render(){
  const term=query.value.trim().toLowerCase();
  const hits=cards.filter(c=>(!episode.value || c.episode===Number(episode.value)) &&
     (!statusMenu.value || c.status===statusMenu.value || (statusMenu.value==='本版撤回' && c.withdrawn)) && c.channels.includes(lane.value) &&
     (!term || c.id.includes(term) || c.html.replace(/<[^>]+>/g,'').toLowerCase().includes(term)));
  const start=pageNumber*12;
  byId('summary').textContent=hits.length ? '共 '+hits.length+' 张 · 显示 '+(start+1)+'–'+Math.min(start+12,hits.length)
      : '当前条件下没有台词卡。';
  byId('list').innerHTML=hits.slice(start,start+12).map(c=>c.html).join('');
  byId('previous').disabled=pageNumber===0; byId('next').disabled=start+12>=hits.length;
}
for(const control of [episode,statusMenu,lane,query]) control.addEventListener('input',()=>{pageNumber=0;render()});
byId('previous').onclick=()=>{pageNumber--;render();byId('summary').scrollIntoView()};
byId('next').onclick=()=>{pageNumber++;render();byId('summary').scrollIntoView()};
render();
</script></html>'''
    (output/"index.html").write_text(page.replace("STYLE", style).replace("DATA", json.dumps(cards,ensure_ascii=False).replace("</","<\\/")))
