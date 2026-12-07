'use strict';

class DebugReplayAudio {
  constructor() {
    this.cues = [];
    this.buffers = new Map();
    this.sources = new Map();
    this.lastCaption = '';
  }

  replace(cues) {
    this.lastCaption = '';
    this.stop();
    this.cues = cues;
    this.buffers.clear();
  }

  async start(stamp) {
    const Audio = window.AudioContext || window.webkitAudioContext;
    if (!this.context) {
      this.context = new Audio();
      this.analyser = this.context.createAnalyser();
      this.analyser.fftSize = 1024;
      this.analyser.connect(this.context.destination);
    }
    await this.context.resume();
    await this.prefetch(stamp, 5000);
  }

  load(id) {
    if (!this.buffers.has(id)) {
      const entry = { buffer: null };
      entry.ready = fetch('/api/debug/clip?' + new URLSearchParams({id}))
        .then(response => {
          if (!response.ok) throw new Error('历史音频不可读');
          return response.arrayBuffer();
        })
        .then(bytes => this.context.decodeAudioData(bytes))
        .then(buffer => { entry.buffer = buffer; })
        .catch(() => { entry.failed = true; });
      this.buffers.set(id, entry);
    }
    return this.buffers.get(id).ready;
  }

  prefetch(stamp, lookahead) {
    const imminent = this.cues.filter(cue => cue.end > stamp && cue.start <= stamp + lookahead);
    const ids = new Set(imminent.map(cue => cue.id));
    for (const id of this.buffers.keys()) {
      if (!ids.has(id) && !this.sources.has(id)) this.buffers.delete(id);
    }
    return Promise.all(imminent.map(cue => this.load(cue.id)));
  }

  sync(stamp, rate) {
    if (!this.context) return;
    this.prefetch(stamp, 5000 * rate);
    const now = this.context.currentTime;
    for (const cue of this.cues) {
      if (cue.start > stamp + 180 * rate) break;
      if (cue.end <= stamp || this.sources.has(cue.id)) continue;
      const buffer = this.buffers.get(cue.id)?.buffer;
      if (!buffer) continue;
      const delta = cue.start - stamp;
      const effectiveStart = Math.max(stamp, cue.start);
      const offset = (cue.offset + effectiveStart - cue.start) / 1000;
      const duration = Math.min((cue.end-effectiveStart)/1000,buffer.duration-offset);
      if (duration <= 0) continue;
      const node = this.context.createBufferSource();
      node.buffer = buffer;
      node.playbackRate.value = rate;
      node.connect(this.analyser);
      const startsAt = now + Math.max(0,delta)/(1000*rate);
      const source = {node, startsAt, endsAt:startsAt+duration/rate, cue};
      this.sources.set(cue.id,source);
      node.onended = () => { node.disconnect(); };
      node.start(startsAt,offset,duration);
    }
    for (const [id,source] of this.sources) {
      if (stamp >= source.cue.end && now >= source.endsAt) this.sources.delete(id);
    }
    const active = [...this.sources.values()].find(source => source.startsAt<=now && now<source.endsAt);
    if (active?.cue.caption) this.lastCaption = active.cue.caption;
    radioVoice.historySignal({caption:this.lastCaption, analyser:active ? this.analyser : null});
  }

  seekCaption(stamp) {
    this.lastCaption = this.cues.findLast(cue => cue.start <= stamp && cue.caption)?.caption || '';
    radioVoice.historySignal({caption:this.lastCaption});
  }

  stop() {
    for (const {node} of this.sources.values()) {
      node.onended = null;
      try { node.stop(); } catch (error) { if (error.name !== 'InvalidStateError') throw error; }
      node.disconnect();
    }
    this.sources.clear();
    radioVoice.historySignal({caption:this.lastCaption});
  }
}

const el = id => document.getElementById(id);
const txt = (id, value) => { el(id).textContent = value; };
const fmt = (v, unit='') => v == null ? '未记录' : (typeof v==='number' ? Number(v.toFixed(3)) : v) + unit;
const timecode = ms => ms == null ? '—' : Math.floor(ms/60000)+':'+(Math.floor(ms/1000)%60).toString().padStart(2,'0')+'.'+(ms%1000).toString().padStart(3,'0');
const titles={ATTACK_WINDOW:'进攻窗口',DEFEND_WINDOW:'防守窗口',LOW_FUEL:'燃油紧张',CAR_CONTACT:'车车接触',DYNAMICS_UNSTABLE:'车辆动态不稳',NONE:'无动作'};
const modelNames={apex_quality:'弯心质量',defence_cost:'防守代价',dynamics_risk:'车辆动态风险',entry_quality:'入弯质量',ers_risk:'ERS 风险',exit_traction:'出弯牵引',front_pressure:'前车压力',fuel_risk:'燃油风险',future_grip_drop_score:'抓地力衰减',future_tyre_wear_delta:'未来胎耗',rear_pressure:'后车压力',rival_pressure:'对手压力',strategy_action:'策略动作',tyre_risk:'轮胎风险',attack_opportunity:'进攻机会',front_attack_commit:'进攻兑现'};
const states={running:'▶ 正在执行',scored:'✓ 已返回评分',dependency:'! 依赖缺失',blocked:'! 执行受限',off:'− 已停用',unknown:'? 无评分记录'};
const reasons={tactical_audio_unavailable:'缺少这条战术指令的可用音频',traffic_at_overlap:'两车已进入并排阶段',too_late_for_action:'留给车手执行的时间不足',rear_pressure:'后车压力限制进攻',superseded:'待播提交被更新的决策替换',expired:'提交已过期',closed:'提交队列已关闭',already_active:'同一条指令正在播放',fallback_rule_only:'回退到规则决策'};
const kinds={start:'已开口',withheld:'未播',suppress:'已拦截',suppressed:'已拦截',cancel:'取消',failed:'失败',complete:'完播',unknown:'交付未知',queue:'排队'};
const modelName = key => modelNames[key] || key;
const action = key => titles[key] || key || '无语音首选';
const source = key => ({rule_engine:'规则引擎',arbiter_default:'仲裁默认',strategy_action_model:'策略动作模型'})[key] || key || '来源未记录';
const segment = v => (v || '路段未记录').replace('Main Straight','主直道').replace(/Corner (\d+) (Braking|Rotation|High Load|Exit)/,(_,n,s)=>'T'+n+' '+({Braking:'制动',Rotation:'转向','High Load':'高负荷',Exit:'出弯'})[s]).replace(/Straight (\d+)/,'直道 $1');
const venue = s => s==='Catalunya'?'西班牙 · 加泰罗尼亚':s || '赛道未记录';
const explain = v => reasons[v] || v || '原因未记录';
const modelMode={active:'决策模式',observe:'仅观察',disabled:'停用'};
let mode='live', version=0, serial=0, eventSeq=0, race='', rows=[], index=0, frame=null, selectedModel='', selectedEvent=null;
let playing=false, timer=0, lastEvents=0, lastLap='', liveBusy=false, archiveTimer=0;
const deep=new URLSearchParams(location.search);
const replayAudio=new DebugReplayAudio();
let replayCursor=0, audioAnchor=0, timeAnchor=0, replayRate=1, pendingPlay=0;
let lastFrameRequest=-1;
let replayEnd=0;
async function api(route,params={}){
  const response=await fetch('/api/debug/'+route+'?'+new URLSearchParams(params),{cache:'no-store'});
  if(!response.ok)throw new Error('读取比赛记录失败（HTTP '+response.status+'）');
  return response.json();
}
function status(msg){txt('connection',msg);}
function fail(e){status(e.message || String(e));}
function stop(){
  pendingPlay++;
  playing=false;
  lastFrameRequest=-1;
  clearTimeout(timer);
  replayAudio.stop();
  if(mode==='live')radioVoice.historySignal(null);
  txt('play','播放');
}
function rowsOf(pairs){
  const dl=document.createElement('dl');
  for(const [key,value] of pairs){
    const row=document.createElement('div'),dt=document.createElement('dt'),dd=document.createElement('dd');
    row.className=key.endsWith('ID')?'kv identifier':'kv';
    dt.textContent=key;dd.textContent=value==null?'未记录':String(value);row.append(dt,dd);dl.append(row);
  }
  return dl;
}
const modelCards=new Map();
let boardRace;
function paintModelCards(f, changes){
  const board=el('groups');
  if(boardRace!==f.race){
    boardRace=f.race;
    modelCards.clear();
    board.replaceChildren();
  }
  const readings=new Map(f.board.models.map(m=>[m.name,m]));
  for(const name of readings.keys()){
    if(modelCards.has(name))continue;
    const group=document.createElement('div'),chips=document.createElement('div');
    const button=document.createElement('button');
    const status=document.createElement('small');
    group.className='group';chips.className='chips';
    button.type='button';button.className='model-card';button.dataset.model=name;
    button.textContent=modelName(name);status.className='model-status';
    chips.append(button);group.append(chips,status);
    button.onclick=()=>{selectedModel=name;modelBoard(frame);};
    modelCards.set(name,{group,button,status});board.append(group);
  }
  for(const [name,{group,button,status}] of modelCards){
    const m=readings.get(name), state=m?.status||'unknown', roles=m?.roles||[];
    const changed=changes.includes(name);
    const stateLabel=m?(states[state]||state):'此帧未记录';
    const detail=[modelName(name),stateLabel,...roles,changed?'较上一帧变化':''].filter(Boolean).join('，');
    group.dataset.status=state;
    button.dataset.changed=String(changed);
    button.setAttribute('aria-pressed',String(name===selectedModel));
    button.setAttribute('aria-label',detail);button.title=detail;
    const score=m?.evidence?.score;
    const visibleState=state==='scored'&&typeof score==='number'?'✓ 评分 '+Number(score.toFixed(2)):stateLabel;
    status.textContent=[visibleState,...roles].join(' · ');
    status.title=[stateLabel,typeof score==='number'?'评分 '+fmt(score):'',...roles].filter(Boolean).join(' · ');
  }
}
function modelBoard(f){
  const b=f.board, winner=f.winner, roles=b.models.filter(m=>m.roles.length);
  txt('count',b.models.length+' 项 · 游戏帧 #'+f.frame);
  txt('winner','决策来源　'+source(winner.source)+' · '+action(f.voice.code)+'　｜　'+(b.admission_recorded?'模型候选 '+b.candidates.length+' 项进入仲裁':'候选输入未记录')+(roles.length?'　｜　'+roles.length+' 项模型参与':''));
  el('winner').classList.toggle('confirmed',Boolean(winner.source && winner.source!=='arbiter_default'));
  const age=b.observation.source_timestamp_ms!=null?f.stamp-b.observation.source_timestamp_ms:null;
  const liveName=b.running.model?modelName(b.running.model)+' 正在执行 · 输入帧 #'+fmt(b.running.frame):
    b.inflight===true?(b.named_sampling?'后台批次处理中 · 采样瞬间未见单模型调用':'后台批次处理中 · 此录制未记录正在执行的单模型名'):
    b.inflight===false?'采样时后台无在途批次':'后台运行状态未记录';
  txt('lane',liveName+(age==null?'':'　｜　最近观察输入距本帧 '+age+' ms'));
  const inline=b.models.filter(m=>m.origin==='frame').map(m=>modelName(m.name));
  const returned=Object.keys(f.input_results?.results||{});
  const work=[];
  if(inline.length)work.push('此帧有执行记录 · '+inline.join('、'));
  if(returned.length)work.push('此帧输入已在 #'+f.input_results.reported+' 返回 '+returned.length+' 项模型记录');
  txt('frame-work',work.join('　｜　'));el('frame-work').hidden=!work.length;
  if(!selectedModel || (boardRace!==f.race && !b.models.some(m=>m.name===selectedModel)))selectedModel=b.models.find(m=>m.status==='running'||m.roles.length)?.name || b.models[0]?.name || '';
  const changes=f.changes||[];el('changed').hidden=!changes.length;txt('changed','↕ '+changes.length+' 项状态与上一采样帧不同');
  paintModelCards(f,changes);
  const m=b.models.find(m=>m.name===selectedModel);
  if(!m){txt('inspection',selectedModel?modelName(selectedModel)+' · 此帧没有模型记录':'本帧没有模型明细');return;}
  const e=m.evidence,where=m.origin==='observation'?'最近一次观察输入':m.origin==='frame'?'本帧输入':'未记录输入';
  const reason=e.disabled_reason==='missing_dependency:lightgbm'?'缺少 LightGBM':e.disabled_reason;
  const score=e.score!=null?'评分 '+fmt(e.score):e.scores?'候选评分 '+JSON.stringify(e.scores):null;
  txt('inspection',[modelName(m.name)+' · '+m.name,modelMode[m.mode]||'模式未记录',where,reason||score,
    ...m.roles,m.status==='running'?'正在执行':null,
    f.input_results?.results[m.name]?'此帧输入的观察回执在 #'+f.input_results.reported+' 返回 · '+(f.input_results.results[m.name].disabled_reason?.replace('missing_dependency:lightgbm','缺少 LightGBM')||(f.input_results.results[m.name].scores?'候选评分已返回':fmt(f.input_results.results[m.name].score))):null].filter(Boolean).join('　｜　'));
}
function telemetrySignals(f){
  const {car,raw}=f;
  const pedal=value=>value==null?null:value*100;
  return {speed:[car.speed_kph,' km/h'],gear:[raw.gear,''],ers:[car.ers_pct,'%'],
    throttle:[pedal(raw.throttle),'%'],brake:[pedal(raw.brake),'%'],
    'front-gap':[car.gap_ahead_s,' s'],'rear-gap':[car.gap_behind_s,' s']};
}
function showTrace(){
  const f=frame;if(!f)return;
  const own=f.events.filter(e=>e.origin===f.id && !(e.kind==='withheld'&&e.code==='ATTACK_WINDOW'&&f.voice.code!==e.code));
  const e=f.events.find(e=>e.id===selectedEvent) || own.find(e=>e.kind==='start') || own.find(e=>e.kind==='withheld') || own[0];
  const same=e?.origin===f.id, why=e?.reason?explain(e.reason):'', rule=f.winner.detail||'此帧未记录规则依据';
  const voice=f.voice.speak_text || action(f.voice.code);
  let headline=action(f.voice.code)+' · 未匹配到开口回执';
  let body=rule;
  if(e){
    const words=e.text || (same?voice:action(e.code));
    headline=(kinds[e.kind]||e.kind)+' · '+words;
    body=(same?'决策帧 #'+f.frame:'原决策帧未定位')+' → 回执帧 #'+e.receipt_game+'。'+(why?why+'。':'')+(same && (!e.code||e.code===f.voice.code)?rule:(e.persona?.trigger?'语音触发条件 · '+e.persona.trigger:'这条输出与当帧的电台首选不同，已保留各自的来源。'));
  }else if(!f.voice.code){
    body=f.fallback.hud_only?'仲裁限制为仪表输出。':f.fallback.voice_allowed===false?'本帧仲裁关闭语音输出。':rule;
  }
  txt('verdict',headline);txt('why',body);txt('trace-frame','游戏帧 #'+f.frame);
  const timing=f.timing, raw=f.raw;
  const received=own.map(v=>(kinds[v.kind]||v.kind)+' #'+v.receipt_game);
  const elsewhere=f.events.filter(v=>v.receipt===f.id&&v.origin!==f.id);
  const clock=e?.event_ms==null?'未记录':new Date(e.event_ms).toLocaleTimeString('zh-CN',{hour12:false})+'.'+String(e.event_ms%1000).padStart(3,'0');
  const columns={
    input:[['燃油',fmt(raw.fuel_in_tank,' kg')],['原始 ERS',fmt(raw.ers_store_energy,' J')],['解码耗时',fmt(timing.decode_latency_ms,' ms')]],
    snapshot:[['圈内距离',fmt(raw.lap_distance_m,' m')],['预计燃油余量',fmt(f.fuel.margin_laps,' 圈')],['组帧耗时',fmt(timing.assemble_latency_ms,' ms')],['快照 ID',f.snapshot]],
    decision:[['策略耗时',fmt(timing.strategy_latency_ms,' ms')],...f.ranked.map((v,i)=>['排序 '+(i+1),action(v.code)+' · '+fmt(v.priority)+' · '+source(v.source)]),
      ...f.suppressed.map(v=>['未入选',action(v.code)+' · '+explain(v.suppression_reason)]),['决策 ID',f.decision]],
    radio:[['计划台词',voice],['提交状态',f.submission.event_type==='submission_accepted'?'已接收':f.submission.event_type||'未记录'],
      ['本次回执',received.join('、')||'未匹配'],['本帧另收到',elsewhere.map(v=>(kinds[v.kind]||v.kind)+' · 原帧 '+fmt(v.origin_game)).join('、')||'无'],
      ['回执时间',e?'L'+e.receipt_lap+' · '+timecode(e.receipt_ms):null],['开口时刻',clock],['提交 ID',f.submission.submission_id]],
  };
  if(e && e.sid!==f.submission.submission_id)columns.radio.push(['回执提交 ID',e.sid]);
  if(e?.binding)columns.radio.push(['输出绑定',e.binding]);
  for(const [column,pairs] of Object.entries(columns))el('trace-'+column).replaceChildren(rowsOf(pairs));
}
function draw(f){
  frame=f;el('content').hidden=false;txt('venue',venue(f.track)+' / 第 '+fmt(f.lap)+' 圈 / '+segment(f.segment));
  for(const [id,reading] of Object.entries(telemetrySignals(f)))txt(id,fmt(...reading));
  txt('clock',timecode(f.lap_ms));txt('frame','#'+f.frame);txt('latency',fmt(f.timing.pipeline_latency_ms,' ms'));txt('choice',action(f.voice.code));
  modelBoard(f);showTrace();
}
function resetView(){
  stop();version++;serial++;eventSeq++;clearTimeout(archiveTimer);selectedEvent=null;frame=null;rows=[];race='';lastLap='';
  el('content').hidden=el('log').hidden=true;el('events').replaceChildren();txt('venue','车载电脑');
  el('history').hidden=mode!=='replay';el('live').setAttribute('aria-pressed',mode==='live');el('replay').setAttribute('aria-pressed',mode==='replay');
}
let eventRows=[];
async function loadEvents(){
  if(!race)return;
  const run=++eventSeq, id=race, kind=el('kind').value;
  const items=[];
  let more=true;
  while(more){
    const result=await api('events',{race:id,kind,offset:items.length,newest:mode==='live'?'1':'0'});
    if(run!==eventSeq||race!==id)return;
    items.push(...result.items);
    more=mode==='replay'&&result.more&&result.items.length>0;
  }
  if(mode==='live'&&document.activeElement===el('events'))return;
  eventRows=items;
  el('events').replaceChildren(new Option(items.length?'定位到一条播报':'没有匹配回执',''),...items.map(row=>{
    const caption=(kinds[row.kind]||row.kind)+' · '+(row.text||action(row.code));
    const stamp='L'+(row.lap??row.receipt_lap)+' · '+timecode(row.lap_ms??row.receipt_ms)+' · '+(row.game==null?'原帧未定位':'决策 #'+row.game)+' → 回执 #'+row.receipt_game;
    return new Option(stamp+' · '+caption+(row.reason?' · '+explain(row.reason):''),row.id);
  }));
  el('events').value=items.some(row=>row.id===selectedEvent)?String(selectedEvent):'';
  el('log').hidden=false;
}
async function openEvent(id,row){
  if(mode==='live'){await switchReplay(id,row.origin||row.receipt,row.id);return;}
  stop();const n=rows.findIndex(v=>v[0]===(row.origin||row.receipt));if(n<0){status('这条回执的来源位于另一场或缺失的采样记录');return;}
  selectedEvent=row.id;await seek(n,false);
}
function frameAt(stamp){
  let lo=0,hi=rows.length-1;
  while(lo<hi){
    const mid=Math.ceil((lo+hi)/2);
    if(rows[mid][1]<=stamp)lo=mid;else hi=mid-1;
  }
  return lo;
}
function options(select,values,code=x=>x,label=x=>x){
  select.replaceChildren(...values.map(v=>new Option(label(v),code(v))));
}
function paintPosition(){
  const elapsed=Math.round(replayCursor-rows[0][1]);
  el('seek').value=elapsed;
  txt('position',timecode(elapsed)+' / '+timecode(Math.round(replayEnd-rows[0][1]))+' · '+(index+1)+' / '+rows.length+' 帧');
}
async function seek(n,clear=true,stamp=null){
  if(!rows.length)return;
  const tag=++serial,ver=version;
  index=Math.max(0,Math.min(rows.length-1,n));
  const row=rows[index];
  if(stamp!==null || !playing)replayCursor=stamp??row[1];
  if(mode==='replay' && !playing)replayAudio.seekCaption(replayCursor);
  if(clear)selectedEvent=null;
  paintPosition();
  el('prev').disabled=index===0;el('next').disabled=index===rows.length-1;
  if(lastLap!==row[2]){lastLap=row[2];options(el('segment'),[...new Set(rows.filter(v=>v[2]===row[2]).map(v=>v[3]||''))],v=>v,segment);}
  el('lap').value=row[2];el('segment').value=row[3]||'';
  const detail=await api('frame',{id:row[0]});if(ver!==version||tag!==serial)return;
  draw(detail);
}
async function selectRace(id,fid,event){
  stop();const seq=++version;serial++;race=id;lastLap='';selectedEvent=event??null;el('content').hidden=el('log').hidden=true;
  replayAudio.replace([]);
  const [loaded,sound]=await Promise.all([api('timeline',{race:id}),
    api('audio',{race:id}).catch(()=>({cues:[],unavailable:true}))]);
  if(seq!==version)return;
  replayAudio.replace(sound.cues);
  rows=loaded;el('race').value=id;if(!rows.length){status('等待记录建立索引');return;}
  replayEnd=Math.max(rows[rows.length-1][1],sound.cues.at(-1)?.end||0);
  el('seek').max=Math.ceil(replayEnd-rows[0][1]);options(el('lap'),[...new Set(rows.map(r=>r[2]))],v=>v,v=>'第 '+v+' 圈');
  let n=fid?rows.findIndex(v=>v[0]===fid):0;
  if(!fid&&deep.get('race')===id&&deep.has('game'))n=rows.findIndex(v=>v[4]===Number(deep.get('game')));
  status('历史实录 · '+rows.length.toLocaleString()+' 帧 · '+(sound.unavailable?'语音档案不可用':sound.cues.length+' 条日语'+(sound.missing?' · 缺 '+sound.missing+' 条音频':'')));
  await Promise.all([seek(Math.max(0,n),false),loadEvents()]);
}
async function switchReplay(preferred,fid,event){
  mode='replay';resetView();const ver=version;status('正在读取比赛索引…');
  const data=await api('races');if(ver!==version)return;
  const label=r=>venue(r.track)+' · '+new Date(r.first).toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false})+' · '+r.laps+' 圈';
  options(el('race'),data.races,r=>r.race,label);
  const archived=preferred||deep.get('race')||localStorage.getItem('gsx-debug-race');
  const chosen=data.races.find(r=>r.race===archived)||data.races[0];
  if(chosen)await selectRace(chosen.race,fid,event);
  else status(data.error||'尚无比赛记录');
  if(!data.indexing || mode!=='replay')return;
  async function refresh(){
    if(mode!=='replay')return;
    const watch=version,currentRace=race,val=await api('races');
    if(mode!=='replay'||watch!==version)return;
    options(el('race'),val.races,r=>r.race,label);el('race').value=currentRace;
    const current=val.races.find(r=>r.race===currentRace);
    if(!race&&val.races.length)await selectRace(val.races[0].race);
    else if(current&&current.n!==rows.length&&!playing){
      const updated=await api('timeline',{race:currentRace});
      if(watch!==version)return;
      const keep=frame?.id;rows=updated;
      if(rows.length){
        replayEnd=Math.max(replayEnd,rows[rows.length-1][1]);
        el('seek').max=Math.ceil(replayEnd-rows[0][1]);
        options(el('lap'),[...new Set(rows.map(r=>r[2]))],v=>v,v=>'第 '+v+' 圈');
        lastLap='';await seek(Math.max(0,rows.findIndex(r=>r[0]===keep)),false);
        status('历史实录 · '+rows.length.toLocaleString()+' 个采样帧');
      }
    }
    if(val.indexing && mode==='replay')archiveTimer=setTimeout(()=>refresh().catch(fail),6000);
  }
  archiveTimer=setTimeout(()=>refresh().catch(fail),6000);
}
async function poll(){
  if(mode!=='live'||liveBusy)return;const ver=version;liveBusy=true;
  try{
    const value=await api('live');if(ver!==version||mode!=='live')return;
    if(value.waiting){el('content').hidden=el('log').hidden=true;lastEvents=0;eventSeq++;txt('venue','车载电脑');status('等待实时遥测 · 最近 2.5 秒没有新帧');return;}
    const newRace=race!==value.race;if(newRace){race=value.race;lastEvents=0;}
    status('实况 · 接收端比赛日志');draw(value);
    if(Date.now()-lastEvents>2000){lastEvents=Date.now();await loadEvents();}
  }catch(e){if(ver===version){el('content').hidden=true;fail(e);}}finally{liveBusy=false;}
}
function tick(){
  if(!playing||mode!=='replay')return;
  const sinceStart=(replayAudio.context.currentTime-audioAnchor)*1000;
  replayCursor=Math.min(replayEnd,timeAnchor+sinceStart*replayRate);
  const next=frameAt(replayCursor);
  if(next!==lastFrameRequest){
    lastFrameRequest=next;
    seek(next).catch(error=>{stop();fail(error);});
  }
  paintPosition();
  replayAudio.sync(replayCursor,replayRate);
  if(replayCursor>=replayEnd){stop();return;}
  timer=setTimeout(tick,30);
}
async function beginPlayback(){
  if(!rows.length)return;
  const request=++pendingPlay;
  const restart=replayCursor>=replayEnd;
  const start=restart?rows[0][1]:replayCursor;
  txt('play','取消');
  try{
    await replayAudio.start(start);
    if(request!==pendingPlay||mode!=='replay')return;
    replayCursor=start;
    if(restart)replayAudio.seekCaption(start);
    replayRate=parseInt(el('rate').value,10);
    audioAnchor=replayAudio.context.currentTime;
    timeAnchor=start;
    playing=true;
    txt('play','暂停');
    tick();
  }catch(error){
    if(request===pendingPlay){stop();fail(error);}
  }
}
el('live').onclick=()=>{if(mode!=='live'){mode='live';resetView();status('等待实时遥测');poll();}};
el('replay').onclick=()=>{if(mode!=='replay')switchReplay().catch(fail);};
el('race').onchange=e=>{localStorage.setItem('gsx-debug-race',e.target.value);selectRace(e.target.value).catch(fail);};
el('lap').onchange=e=>{stop();seek(rows.findIndex(r=>r[2]===Number(e.target.value))).catch(fail);};
el('segment').onchange=e=>{stop();seek(rows.findIndex(r=>r[2]===+el('lap').value&&(r[3]||'')===e.target.value)).catch(fail);};
el('seek').oninput=e=>{
  stop();
  if(!rows.length)return;
  const stamp=Math.min(replayEnd,rows[0][1]+Number(e.target.value));
  seek(frameAt(stamp),true,stamp).catch(fail);
};
el('prev').onclick=()=>{stop();seek(index-1).catch(fail);};el('next').onclick=()=>{stop();seek(index+1).catch(fail);};
el('play').onclick=()=>{if(el('play').textContent==='播放')beginPlayback();else stop();};
el('rate').onchange=()=>{if(playing){stop();beginPlayback();}};
window.addEventListener('pagehide',stop);
el('kind').onchange=()=>loadEvents().catch(fail);
el('events').onchange=e=>{
  const event=eventRows.find(row=>String(row.id)===e.target.value);
  if(event)openEvent(race,event).catch(fail);
};
if(deep.has('race'))switchReplay(deep.get('race')).catch(fail);else poll();
setInterval(poll,300);
