(() => {
  const el = id => document.getElementById(id);
  const timeline = el('timeline');
  const rate = el('rate');
  const modes = document.querySelector('.modes');
  const transport = document.querySelector('.transport');
  const terminal = el('terminal');
  const markers = el('cue-markers');
  const list = el('sessions');
  const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');
  const number = new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 });
  const demoDuration = 28;
  const demoTrace = Array.from({ length: 281 }, (_, i) => {
    const time = i / 10;
    const car = sample(time).car;
    return [time, car.speed_kph, car.throttle, car.brake];
  });

  let sessions = [];
  let active = null;
  let activeLap = null;
  let mode = 'demo';
  let view = 'cockpit';
  const local = document.documentElement.hasAttribute('data-local-telemetry');
  let cockpitSource = local ? 'live' : 'playback';
  const liveView = () => cockpitSource === 'live' && view === 'cockpit';
  const standby = {...demoPayload, session:{track:'—', lap_number:'—', position:'—'}, car:{},
    tyres:{}, damage:{}, strategy:{primary_action:'NONE', message:'等待 F1 25 遥测'}};
  let liveFrame = null;
  let qaActive = false;
  document.addEventListener('qa-session', event => {
    qaActive = Boolean(event.detail);
    if (qaActive) monitorCue.pause();
  });
  let cueButtons = [];
  let lastCue;
  let duration = 0;
  let seek = 0;
  let playing = false;
  let lastTick = null;
  let lastPaint = -Infinity;
  let lastPedal = -Infinity;
  let frame = 0;
  let scrubFrame = 0;
  let pendingSeek = 0;
  let resumeAfterSeek = false;
  let reveal = [];

  const monitorCue = el('monitor-cue');
  const soundToggle = el('monitor-sound');
  let soundEnabled = true;
  try { soundEnabled = localStorage.getItem('asurada.monitorSound') !== 'off'; } catch {}
  function syncSoundToggle() {
    soundToggle.textContent = soundEnabled ? '提示音开' : '提示音关';
    soundToggle.setAttribute('aria-pressed', String(soundEnabled));
  }
  function playMonitorCue() {
    if (!soundEnabled || qaActive || view !== 'terminal' || document.hidden) return;
    monitorCue.currentTime = 0;
    monitorCue.play().catch(error => {
      if (error.name !== 'AbortError') setNotice('浏览器未能播放提示音。', true);
    });
  }
  soundToggle.addEventListener('click', () => {
    soundEnabled = !soundEnabled;
    try { localStorage.setItem('asurada.monitorSound', soundEnabled ? 'on' : 'off'); } catch {}
    syncSoundToggle();
    if (!soundEnabled) monitorCue.pause();
  });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) monitorCue.pause();
  });
  syncSoundToggle();

  function timecode(seconds) {
    const tenths = Math.round(seconds * 10);
    return String(Math.floor(tenths / 600)).padStart(2, '0') + ':' +
      (tenths % 600 / 10).toFixed(1).padStart(4, '0');
  }

  function readCues(source, offset, duration) {
    if (!Array.isArray(source)) return [];
    return source.flatMap(event => {
      if (!event || !Number.isFinite(event.time) || !Number.isFinite(event.duration) ||
          event.duration <= 0 || typeof event.text !== 'string' || !event.text.trim()) return [];
      const time = event.time - offset;
      if (time < 0 || time >= duration) return [];
      const measured = Array.isArray(event.envelope) && event.envelope.length > 0 &&
        Number.isFinite(event.step) && event.step > 0;
      return [{
        time,
        duration: event.duration,
        text: event.text,
        envelope: measured ? event.envelope : null,
        step: measured ? event.step : null,
      }];
    }).sort((a, b) => a.time - b.time);
  }

  function ingest(raw) {
    const data = Array.isArray(raw) ? raw : [raw];
    return data.flatMap((entry, index) => {
      if (!Array.isArray(entry?.laps)) return [];
      const laps = entry.laps.flatMap((lap, lapIndex) => {
        if (!Array.isArray(lap?.pts)) return [];
        const points = lap.pts.filter(point => Array.isArray(point) && Number.isFinite(point[0]) &&
          Number.isFinite(point[1])).map(point => point.slice(0, 11));
        points.sort((a, b) => a[0] - b[0]);
        if (points.length < 2 || points[0][0] === points.at(-1)[0]) return [];
        const start = points[0][0];
        for (const point of points) point[0] -= start;
        const duration = points.at(-1)[0];
        const cues = Array.isArray(lap.cues) ? readCues(lap.cues, start, duration) :
          Number.isFinite(lap.start) ? readCues(entry.replay?.broadcasts, lap.start + start, duration) : [];
        function checkpoints(times) {
          if (!Array.isArray(times) || times.length!==3) return null;
          const result=times.map(t=>Number.isFinite(t)?t-start:NaN);
          return result.every((t,i)=>t>=0 && t<=duration && (!i || t>result[i-1]))?result:null;
        }
        return [{ sectorStarts:checkpoints(lap.sectorStarts),turn14:checkpoints(lap.turn14),number: Number.isFinite(lap.n) ? lap.n : lapIndex + 1, points, duration, cues }];
      });
      if (!laps.length) return [];
      return [{
        name: String(entry.name || entry.venue || entry.track || ('导入回放 ' + (index + 1))),
        track: String(entry.track || entry.venue || '本地回放'),
        laps,
      }];
    });
  }

  function rowAt(points, time) {
    let lo = 0;
    let hi = points.length - 1;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (points[mid][0] < time) lo = mid + 1;
      else hi = mid;
    }
    const right = points[lo];
    const left = points[lo - 1] || right;
    const span = right[0] - left[0];
    const ratio = span > 0 ? clamp01((time - left[0]) / span) : 0;
    const nearest = ratio < .5 ? left : right;
    const missing = span > 2 && Math.abs(time - nearest[0]) > .5;
    const interpolate = index => {
      if (span <= 2 && Number.isFinite(left[index]) && Number.isFinite(right[index]))
        return lerp(left[index], right[index], ratio);
      return !missing && Number.isFinite(nearest[index]) ? nearest[index] : null;
    };
    return { speed_kph: interpolate(1), throttle: interpolate(2), brake: interpolate(3),
      gear: !missing && Number.isFinite(nearest[4]) ? nearest[4] : null, rpm: interpolate(5),
      ers_pct: interpolate(8), fuel_laps_remaining: interpolate(10) };
  }

  function activeCues() {
    return mode === 'demo' ? signalData.demo : (activeLap?.cues || []);
  }

  function lookupCue(time) {
    return activeCues().find(cue => time >= cue.time && time < cue.time + cue.duration);
  }

  function getPayload(time) {
    if (liveView()) return liveFrame || standby;
    if (mode === 'demo') return sample(time);
    if (!activeLap) return demoPayload;
    return {
      session: { track: active.track, lap_number: activeLap.number, position: '—' },
      car: rowAt(activeLap.points, time),
      tyres: {},
      damage: {},
      gaps: {},
      strategy: { primary_action: 'NONE', message: '等待播报记录' },
    };
  }

  function paintCues(payload) {
    if (liveView()) {
      radioVoice.sync(payload, true, false);
      return;
    }
    const cue = lookupCue(seek);
    if (cue !== lastCue) {
      for (const item of cueButtons) item.button.dataset.active = String(item.cue === cue);
      lastCue = cue;
    }
    radioVoice.sync(payload, mode === 'replay', false, cue ? {
      text: cue.text,
      level: radioVoice.envelopeLevel(cue, seek - cue.time),
      hasSignal: Boolean(cue.envelope),
      label: mode === 'demo' ? '模拟播报' : (playing ? '播报回放' : '播报定位'),
    } : null);
  }

  function renderCues() {
    lastCue = undefined;
    const cues = activeCues();
    cueButtons = cues.map((cue, index) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'cue-marker';
      button.style.left = Math.max(2, Math.min(98, cue.time / duration * 100)) + '%';
      button.textContent = index + 1;
      button.title = timecode(cue.time) + ' ' + cue.text;
      button.setAttribute('aria-label', button.title);
      button.addEventListener('click', () => {
        setPlaying(false);
        jumpTo(cue.time);
      });
      return { cue, button };
    });
    markers.replaceChildren(...cueButtons.map(item => item.button));
  }

  function paint(now, jump = false) {
    const payload = getPayload(seek);
    const car = payload.car;
    state.current = payload;
    if (jump && !liveView()) {
      updatePedalHistory({}, true);
      for (let t = Math.max(0, seek - 1.5); t < seek; t += .05)
        updatePedalHistory(getPayload(t).car);
      state.smoothSpeed = car.speed_kph ?? 0;
      state.smoothRpm = car.rpm ?? 0;
      state.smoothErs = car.ers_pct ?? 0;
      state.smoothFuel = car.fuel_laps_remaining ?? 0;
    }
    if (!liveView() && (jump || now - lastPedal >= 46)) {
      lastPedal = now;
      updatePedalHistory(car);
    }

    const progress = duration ? seek / duration : 0;
    el('playhead').style.transform = 'translateX(' + Math.min(99.9, progress * 100) + '%)';
    el('chart-progress').style.transform = 'scaleX(' + progress + ')';
    if (view === 'terminal') {
      if (mapMode === 'full') fullMap.paintCar(seek);
      else paintCorner(seek);
      const mapCar = el('map-car');
      const run = mode === 'replay' && mappedRuns.find(points => points[0].time<=seek && points.at(-1).time>=seek);
      if (run) placeCar(mapCar,run,seek,.001);
      else mapCar.setAttribute('visibility','hidden');
    }
    if (!jump && now - lastPaint < 54) return;
    if (view === 'terminal' && mode === 'replay') {paintSamples();paintSector();}
    paintCues(payload);
    lastPaint = now;
    timeline.value = seek;
    timeline.setAttribute('aria-valuetext', timecode(seek) + ' / ' + timecode(duration));
    el('clock').value = timecode(seek);
    if (mode==='replay') {
      const carMarker=el(mapMode==='full'?'course-car':'corner-car');
      carMarker.setAttribute('aria-valuemax',duration);
      carMarker.setAttribute('aria-valuenow',seek.toFixed(3));
    }
    el('speed').value = Number.isFinite(car.speed_kph) ? number.format(car.speed_kph) : '—';
    el('gear').textContent = car.gear === 0 ? 'N' : car.gear === -1 ? 'R' : (car.gear ?? '—');
    el('rpm').textContent = Number.isFinite(car.rpm) ? number.format(car.rpm) : '—';
    el('ers').textContent = Number.isFinite(car.ers_pct) ? number.format(car.ers_pct) + '%' : '—';
    el('fuel').textContent = Number.isFinite(car.fuel_laps_remaining) ? car.fuel_laps_remaining.toFixed(1) + ' 圈' : '—';
  }

  function tick(now) {
    const elapsed = lastTick === null ? 0 : Math.min(.1, (now - lastTick) / 1000);
    lastTick = now;
    const next = seek + elapsed * Number(rate.value);
    const end = cornerEnd ?? duration;
    if (next >= end) {
      const nextLap = mode === 'replay' && view !== 'terminal' && cornerEnd === null && active.laps[active.laps.indexOf(activeLap) + 1];
      if (nextLap) {
        selectLap(active, nextLap);
        jumpTo(next-end);
        setPlaying(true);
        return;
      }
      seek = end;
      cornerEnd = null;
      paint(now, true);
      setPlaying(false);
      return;
    }
    seek = next;
    paint(now);
    frame = requestAnimationFrame(tick);
  }

  function setPlaying(value) {
    cancelAnimationFrame(frame);
    playing = value && duration > 0;
    lastTick = null;
    el('play-label').textContent = playing ? '暂停' : (view === 'terminal' ? '继续播放' : '播放');
    el('play-icon').setAttribute('href', playing ? '#icon-pause' : '#icon-play');
    paintCues(getPayload(seek));
    if (playing) {
      if (seek >= duration) jumpTo(0);
      frame = requestAnimationFrame(tick);
    }
  }

  function jumpTo(time) {
    cornerEnd = null;
    seek = Math.max(0, Math.min(time, duration));
    paint(performance.now(), true);
  }

  function tracePath(points, index, max) {
    const stride = Math.max(1, Math.floor(points.length / 950));
    const path = [];
    let previous = -Infinity;
    for (let i = 0; i < points.length; i += 1) {
      if (i % stride && i !== points.length - 1) continue;
      const row = points[i];
      if (!Number.isFinite(row[index])) {
        previous = -Infinity;
        continue;
      }
      const x = (row[0] / duration * 800).toFixed(2);
      const y = (71 - clamp01(row[index] / max) * 64).toFixed(2);
      path.push((row[0] - previous > 2 ? 'M' : 'L') + x + ' ' + y);
      previous = row[0];
    }
    return path;
  }

  function drawChart(points) {
    const speed = tracePath(points, 1, 360);
    el('speed-trace').setAttribute('d', speed.join(' '));
    el('throttle-trace').setAttribute('d', tracePath(points, 2, 1).join(' '));
    el('brake-trace').setAttribute('d', tracePath(points, 3, 1).join(' '));
    const shape = speed.join(' ');
    const area = speed.length && !speed.slice(1).some(segment => segment.startsWith('M'))
      ? shape + ' L800 78 L0 78 Z' : '';
    el('speed-area').setAttribute('d', area);
  }

  let mappedRuns = [];
  let comparison = null;
  let shownLaps = new Set();
  let pendingEntryCue = false;
  let corner = [];
  let cornerEnd = null;

  let mapMode = 'full', focusedTurn=false;
  const sectorButtons=[...el('sector-strip').children];
  function paintSector() {
    if (!activeLap?.sectorStarts) return;
    const index=activeLap.sectorStarts.findLastIndex(t=>t<=seek);
    const title=active.track.toUpperCase()+' · S'+(index+1);
    if(el('analysis-track').textContent===title) return;
    el('analysis-track').textContent=title;
    sectorButtons.forEach((button,i)=>button.setAttribute('aria-pressed',String(i===index)));
  }
  sectorButtons.forEach((button,i)=>button.onclick=()=>{
    if (!activeLap?.sectorStarts) return;
    setPlaying(false); focusedTurn=false; fullMap.reset(); setMapMode('full');
    drawComparison(); jumpTo(activeLap.sectorStarts[i]);
  });
  const display = document.querySelector('.analysis-display');
  const fullMap = createLapMap(time => {
    if (active?.track==='Shanghai' && activeLap.turn14 && !focusedTurn &&
        time>=activeLap.turn14[0]-.7 && time<=activeLap.turn14[2]+.7) {showBend(time);return;}
    setPlaying(false);
    jumpTo(time);
  });
  function enableCarDrag(id,getFrames) {
    const car=el(id), svg=car.ownerSVGElement;
    let drag=null;
    function timeOnMap() {
      if (id==='corner-car' && corner.length && (seek<corner[0].time || seek>corner.at(-1).time))
        return comparison.time;
      return seek;
    }
    function locate(event) {
      if (drag?.id!==event.pointerId) return;
      const matrix=(id==='course-car'?el('world-scene'):svg).getScreenCTM();
      if (!matrix) return;
      const target=new DOMPoint(event.clientX,event.clientY).matrixTransform(matrix.inverse());
      const current=drag.frame;
      let best=Infinity, next=current;
      for (const p of drag.frames) {
        const score=Math.hypot(p.x-target.x,p.y-target.y)+.035*Math.abs(p.s-current.s)+.002*Math.abs(p.time-current.time);
        if (score<best) {next=p;best=score;}
      }
      if (next!==current) {drag.frame=next;jumpTo(next.time);}
    }
    car.addEventListener('pointerdown',event=>{
      if (event.button!==0 || drag) return;
      const time=timeOnMap(), frames=getFrames(time);
      if (!frames?.length) return;
      event.stopPropagation();event.preventDefault();
      clearScrub();setPlaying(false);fullMap.stopCamera();
      const frame=frames.reduce((a,b)=>Math.abs(a.time-time)<=Math.abs(b.time-time)?a:b);
      drag={id:event.pointerId,frames,frame,x:event.clientX,y:event.clientY,moved:false};
      car.focus({preventScroll:true});car.setPointerCapture(event.pointerId);
      jumpTo(frame.time);
    });
    car.addEventListener('pointermove',event=>{
      if (drag?.id!==event.pointerId) return;
      event.stopPropagation();
      if (Math.hypot(event.clientX-drag.x,event.clientY-drag.y)>1) drag.moved=true;
      if (drag.moved) locate(event);
    });
    car.addEventListener('pointerup',event=>{
      if (drag?.id!==event.pointerId) return;
      event.stopPropagation();
      if (drag.moved) locate(event);
      drag=null;
    });
    car.addEventListener('lostpointercapture',()=>{drag=null;});
    car.addEventListener('click',event=>event.stopPropagation());
    car.addEventListener('keydown',event=>{
      if (!['ArrowLeft','ArrowRight'].includes(event.key)) return;
      event.preventDefault();event.stopPropagation();
      const time=timeOnMap(), frames=getFrames(time);
      const next=event.key==='ArrowRight'?frames?.find(p=>p.time>time+.00001):frames?.findLast(p=>p.time<time-.00001);
      if (next) {clearScrub();setPlaying(false);jumpTo(next.time);}
    });
  }
  enableCarDrag('course-car',time=>activeLap && lineMonitor.runs(activeLap).find(run=>run[0].time<=time && run.at(-1).time>=time));
  enableCarDrag('corner-car',()=>comparison?.frames);
  let sampleRows = [];
  function resetSamples() {
    const laps = [activeLap, ...active.laps.filter(lap => lap !== activeLap && shownLaps.has(lap))];
    sampleRows = laps.map(lap => {
      const row = document.createElement('tr');
      row.style.setProperty('--lap-color',lineMonitor.lapColor(active.laps.indexOf(lap)));
      const cells = Array.from({length:7},() => row.insertCell());
      cells[0].textContent = (lap === activeLap ? '主圈 ' : 'LAP ') + lap.number;
      return {lap,row,cells};
    });
    el('sample-rows').replaceChildren(...sampleRows.map(entry => entry.row));
    paintSamples();
  }
  function paintSamples() {
    if (!sampleRows.length) return;
    const base = rowAt(activeLap.points,seek);
    const anchor = sampleRows.length > 1 && lineMonitor.anchorAt(activeLap,seek);
    const fmt = (value,scale=1,unit='') => Number.isFinite(value) ? Math.round(value*scale)+unit : '—';
    for (const {lap,cells} of sampleRows) {
      const reference = lap === activeLap;
      const hit = !reference && anchor && lineMonitor.match(lap,anchor.p,anchor.heading);
      const data = reference ? base : hit ? rowAt(lap.points,hit.p.time) : {};
      const delta = Number.isFinite(base.speed_kph) && Number.isFinite(data.speed_kph) ? Math.round(data.speed_kph-base.speed_kph) : null;
      const values = [fmt(data.speed_kph),reference ? '基准' : delta===null ? '—' : (delta>0?'+':'')+delta,
        fmt(data.throttle,100,'%'),fmt(data.brake,100,'%'),data.gear===0?'N':data.gear===-1?'R':data.gear??'—',fmt(data.rpm)];
      values.forEach((v,i)=>{if (cells[i+1].textContent!==String(v)) cells[i+1].textContent=v;});
    }
  }

  function setMapMode(next) {
    mapMode=next;
    display.dataset.map=next;
    el('view-full').setAttribute('aria-pressed',String(next==='full' && !focusedTurn));
    el('view-bend').setAttribute('aria-pressed',String(next==='bend' || focusedTurn));
    el('map-guide').textContent=next==='full' ? '拖动赛车定位，滚轮或双指缩放，拖动空白处平移。' : '拖动赛车定位，点击弯道图叠加下一圈，右下小图可选弯。';
    if (active && physicsMapCode(active.track)) el('map-guide').textContent='拖动赛车查看瞬时遥测，滚轮或双指缩放。'+(activeLap?.sectorStarts?'点击赛段可跳到起点。':'');
    fullMap.viewport();
  }
  function showBend(time) {
    if (!activeLap) return;
    setPlaying(false);
    if (physicsMapCode(active.track)) {
      const turn=active.track==='Shanghai'?activeLap.turn14:null;
      focusedTurn=Boolean(turn && time>=turn[0]-.7 && time<=turn[2]+.7);
      setMapMode('full');
      drawComparison();
      jumpTo(time);
      fullMap.frameAt(focusedTurn?turn[1]:time);
      return;
    }
    comparison=lineMonitor.build(active.laps,activeLap,time,active.track);
    setMapMode('bend');
    drawComparison(true);
    jumpTo(time);
  }
  el('view-full').onclick=()=>{
    if (!activeLap) return;
    focusedTurn=false; setMapMode('full'); fullMap.reset(); drawComparison();
  };
  el('view-bend').onclick=()=>showBend(active?.track==='Shanghai' && activeLap.turn14?activeLap.turn14[1]:seek);
  el('play-lap').onclick=()=>{
    if (!activeLap) return;
    focusedTurn=false; setMapMode('full');
    fullMap.reset(); shownLaps.add(activeLap); drawComparison();
    jumpTo(0); setPlaying(true);
  };

  function clearCorner() {
    comparison = null;
    corner = [];
    cornerEnd = null;
  }

  function loadMap(points) {
    mappedRuns = trackProjection(trackRuns(points), 40, 34, 3);
    const path = mappedRuns.map(trackLine).join(' ');
    el('terminal-map').setAttribute('d', path);
    el('dock-map').setAttribute('d', path);
    el('map-pick').disabled = !mappedRuns.length;
    el('map-hint').textContent = mappedRuns.length ? '点选弯道' : '无位置记录';
  }

  function revealLines(paths, audible) {
    if (!paths.length || view !== 'terminal') return;
    if (!reducedMotion.matches) {
      for (const path of paths) {
        const origin = path.dataset.origin;
        path.animate([{clipPath: 'circle(9px at ' + origin + ')'},
          {clipPath: 'circle(1100px at ' + origin + ')'}],
          {duration: 290, easing: 'ease-out'});
      }
    }
    if (audible) playMonitorCue();
  }

  function appendLine(line) {
    const path = document.createElementNS('http://www.w3.org/2000/svg','path');
    path.dataset.lap = String(line.lap.number);
    path.setAttribute('d', trackLine(line.points));
    path.setAttribute('stroke', line.color);
    path.setAttribute('stroke-width', line.lap === activeLap ? 2.5 : 1.85);
    const apexDistance = p => Math.hypot(p.x-320,p.y-155);
    const apex = line.points.reduce((a,b) => apexDistance(a) < apexDistance(b) ? a : b);
    path.style.transformBox = 'view-box';
    path.dataset.origin = apex.x / 640 * 100 + '% ' + apex.y / 480 * 100 + '%';
    el('lap-lines').append(path);
    return path;
  }

  function paintEdgeMeasure() {
    const measure = shownLaps.has(activeLap) && comparison?.surface?.measure;
    el('edge-measure').setAttribute('d',measure ? trackLine([measure.point,measure.foot]) : '');
    const detail = measure && (measure.distance < 1 ? '贴近弯内参考线（估算不足 1 米）' :
      '距弯内参考线约 '+Math.round(measure.distance)+' 米');
    el('edge-distance').textContent = measure ? '第 '+activeLap.number+' 圈选点，车身中心'+detail+'。' : '';
  }

  function toggleLine(line, button) {
    const wasShown = shownLaps.has(line.lap);
    button.setAttribute('aria-pressed', String(!wasShown));
    if (mapMode === 'full') {
      if (wasShown) shownLaps.delete(line.lap); else shownLaps.add(line.lap);
      fullMap.draw(shownLaps); resetSamples();
      if (!wasShown) playMonitorCue();
      return;
    }
    if (wasShown) {
      shownLaps.delete(line.lap);
      const path = Array.from(el('lap-lines').children).find(p => p.dataset.lap === String(line.lap.number));
      path?.remove();
    } else {
      shownLaps.add(line.lap);
      revealLines([appendLine(line)], true);
    }
    resetSamples();
    paintEdgeMeasure();
    paintCorner(seek);
  }

  function advanceDrawing() {
    const next = comparison?.lines.find(line => !shownLaps.has(line.lap));
    if (next) {
      const button = el('line-key').children[active.laps.indexOf(next.lap)];
      toggleLine(next, button);
    } else if (comparison) {
      revealLines([...el('lap-lines').children], true);
    }
  }
  el('bend-screen').addEventListener('click', advanceDrawing);
  el('bend-screen').addEventListener('keydown', event => {
    if (event.key !== 'Enter' && event.key !== ' ') return;
    event.preventDefault();
    if (!event.repeat) advanceDrawing();
  });

  function drawComparison(audible = false) {
    const lines = comparison?.lines || [];
    const selected = lines.find(line => line.lap === activeLap);
    corner = selected?.points || [];
    const overview = mapMode === 'full';
    const hasMap = lineMonitor.runs(activeLap).length > 0;
    el('no-position').hidden = overview ? hasMap : Boolean(selected);
    el('view-bend').disabled = !hasMap;
    el('corner-replay').hidden = overview && !focusedTurn;
    el('view-full').disabled = !hasMap;
    el('corner-replay').disabled = !selected && !focusedTurn;
    el('analysis-track').textContent = active.track.toUpperCase();
    paintSector();
    const key = el('line-key');
    const lastScroll = key.scrollTop;
    key.replaceChildren(...active.laps.map(lap => {
      const index = active.laps.indexOf(lap);
      const line = overview ? (lineMonitor.runs(lap).length ? {lap,color:lineMonitor.lapColor(index)} : null)
        : lines.find(item => item.lap === lap);
      const button = document.createElement('button');
      button.type = 'button';
      button.disabled = !line;
      button.setAttribute('aria-pressed', String(Boolean(line) && shownLaps.has(lap)));
      button.setAttribute('aria-label', '第 ' + lap.number + ' 圈走线' + (line ? '' : '，此弯无数据'));
      const swatch = document.createElement('i');
      if (line) swatch.style.setProperty('--line', line.color);
      button.append(swatch, 'LAP ' + String(lap.number).padStart(2, '0'));
      if (line) button.onclick = () => toggleLine(line, button);
      return button;
    }));
    key.scrollTop = lastScroll;
    resetSamples();
    if (overview) {
      fullMap.draw(shownLaps);
      const hasEdges=Object.hasOwn(circuitEdges,active.track);
      const fromGame=Boolean(physicsMapCode(active.track));
      display.classList.toggle('has-surface',hasEdges || fromGame);
      const [begin,,end]=focusedTurn?activeLap.turn14:[0,0,activeLap.duration];
      el('corner-range').textContent=(focusedTurn?'T14 · ':'')+timecode(begin)+'–'+timecode(end);
      const samples=focusedTurn?activeLap.points.filter(p=>p[0]>=begin && p[0]<=end):activeLap.points;
      const slowest=samples.reduce((min,point)=>Math.min(min,point[1]),Infinity);
      el('analysis-vmin').textContent=Math.round(slowest)+' km/h';
      el('map-window').setAttribute('d',focusedTurn?mappedRuns.map(run=>trackLine(run.filter(p=>p.time>=begin && p.time<=end))).join(' '):'');
      el('edge-source').textContent=fromGame?'路面、标线、路肩和草地轮廓取自本站《F1 25》游戏地面物理网格。':hasEdges ? (active.track==='Monaco'?'白线为 F1 2017 摩纳哥边界参考。':'白线为 F1 25 独立采集的赛道边界。') : '此场仅有实录走线。';
      el('edge-distance').textContent='';
      if (audible && hasMap) playMonitorCue();
      return;
    }
    const surface = comparison?.surface;
    el('bend-sheet').setAttribute('visibility',surface?'visible':'hidden');
    if (surface) el('bend-sheet').setAttribute('transform',comparison.mapTransform);
    display.classList.toggle('has-surface',Boolean(surface));
    el('edge-source').textContent = !surface ? '仅显示实录走线，此处缺少已核对的赛道边界。' :
      active.track === 'Monaco' ? '白线为 F1 2017 摩纳哥边界参考，局部与本版可能有差异。' :
      '白线为 F1 25 沿赛道边缘独立采集的参考线。';
    paintEdgeMeasure();
    el('lap-lines').replaceChildren();
    const visible = lines.filter(line => shownLaps.has(line.lap));
    const paths = visible.map(appendLine);
    const begin = corner[0]?.time, end = corner.at(-1)?.time;
    el('corner-range').textContent = selected ? timecode(begin) + '–' + timecode(end) : '—';
    el('analysis-vmin').textContent = selected ? Math.round(Math.min(...corner.map(q=>q.speed))) + ' km/h' : '—';
    el('map-window').setAttribute('d', mappedRuns.map(run=>trackLine(run.filter(q=>q.time>=begin && q.time<=end))).join(' '));
    revealLines(paths, audible);
    paintCorner(seek);
  }

  function replayCorner() {
    if (focusedTurn && activeLap.turn14) {
      const [begin,,end]=activeLap.turn14;
      jumpTo(begin); cornerEnd=end; setPlaying(true); return;
    }
    if (!corner.length) return;
    shownLaps.add(activeLap);
    drawComparison(true);
    jumpTo(corner[0].time);
    cornerEnd = corner.at(-1).time;
    setPlaying(true);
  }

  function trackPosition(run,time) {
    let lo=0, hi=run.length-1;
    while (lo<hi) {
      const mid=(lo+hi)>>1;
      if (run[mid].time<time) lo=mid+1;
      else hi=mid;
    }
    const right=run[lo], left=run[Math.max(0,lo-1)];
    const k = (time-left.time)/(right.time-left.time || 1);
    return {x:lerp(left.x,right.x,k),y:lerp(left.y,right.y,k)};
  }

  function paintCorner(time) {
    const car = el('corner-car');
    if (!corner.length || !shownLaps.has(activeLap)) {
      car.setAttribute('visibility','hidden');
      return;
    }
    const start=corner[0].time, end=corner.at(-1).time;
    const outside=time<start || time>end;
    if (outside && playing) {
      car.setAttribute('visibility','hidden');
      return;
    }
    // A paused overview shows the selected bend. Playback uses the recorded time.
    const t=outside ? comparison.time : time;
    placeCar(car,corner,t,.3);
  }

  function placeCar(car,run,t,minMotion) {
    const start=run[0].time, end=run.at(-1).time;
    const pos=trackPosition(run,t);
    let dx=0, dy=0;
    for (const radius of [.12,.3,.65,1.2]) {
      const before=trackPosition(run,Math.max(start,t-radius)), after=trackPosition(run,Math.min(end,t+radius));
      dx=after.x-before.x;
      dy=after.y-before.y;
      if (Math.hypot(dx,dy)>minMotion) break;
    }
    if (Math.hypot(dx,dy)<=minMotion) {
      car.setAttribute('visibility','hidden');
      return;
    }
    const angle=Math.atan2(dy,dx)*180/Math.PI+90;
    car.setAttribute('transform','translate('+pos.x+' '+pos.y+') rotate('+angle+')');
    car.setAttribute('visibility','visible');
  }

  el('map-pick').addEventListener('click', event => {
    if (!mappedRuns.length || !activeLap) return;
    const svg = el('terminal-map').ownerSVGElement;
    const transform = svg.getScreenCTM();
    if (!transform) return;
    const target = new DOMPoint(event.clientX, event.clientY).matrixTransform(transform.inverse());
    let best = Infinity, selected;
    for (const run of mappedRuns) for (const point of run) {
      const distance = event.detail ? Math.hypot(target.x-point.x, target.y-point.y) : Math.abs(seek-point.time);
      if (distance < best) { best = distance; selected = point; }
    }
    showBend(selected.time);
  });
  el('corner-replay').addEventListener('click', replayCorner);

  function renderSessions() {
    list.replaceChildren();
    for (const session of sessions) {
      const card = document.createElement('button');
      card.type = 'button';
      card.className = 'session-card';
      const label = document.createElement('span');
      label.className = 'session-name';
      label.textContent = session.name;
      card.append(label);
      card.addEventListener('click', () => {
        if (active === session && mode === 'replay') return;
        selectLap(session, session.laps[0], true);
      });
      list.append(card);
      session.card = card;
    }
  }

  function highlightSelected() {
    for (const session of sessions)
      session.card.setAttribute('aria-pressed', String(mode === 'replay' && session === active));
  }

  function animateChange() {
    if (view !== 'terminal' || reducedMotion.matches) return;
    reveal.forEach(animation => animation.cancel());
    reveal = [el('chart'), el('terminal-map')].map(node => node.animate(
      [{ opacity: .45, transform: 'translateY(3px)' }, { opacity: 1, transform: 'translateY(0)' }],
      { duration: 290, easing: 'cubic-bezier(.22,.8,.26,1)' },
    ));
  }

  function showView(next, source) {
    if (source) cockpitSource = source;
    else if (local && next === 'cockpit' && view === 'terminal' && activeLap && !liveFrame)
      cockpitSource = 'playback';
    view = next;
    document.body.dataset.view = next;
    document.body.dataset.liveDial = String(liveView());
    const inTerminal = next === 'terminal';
    terminal.inert = !inTerminal;
    if (!inTerminal) { monitorCue.pause(); pendingEntryCue = false; }
    const mount = el(inTerminal ? 'terminal-transport' : 'cockpit-transport');
    if (!mount.contains(transport)) mount.append(transport);
    modes.dataset.mode = inTerminal ? 'replay' : 'demo';
    el('mode-demo').setAttribute('aria-pressed', String(!inTerminal));
    el('mode-replay').setAttribute('aria-pressed', String(inTerminal));
    el('computer-open').setAttribute('aria-expanded', String(inTerminal));
    el('computer-open').setAttribute('aria-label', inTerminal ? '返回驾驶座舱' : '打开车载电脑回放');
    el('live-dial').hidden = !local || liveView();
    if (liveView()) {
      setPlaying(false);
      updatePedalHistory({}, true);
      syncMode();
      displayLive();
    } else if (local) {
      syncMode();
      paint(performance.now(), true);
    }
  }

  if (!local) {
    el('local-qa-link').addEventListener('click', event => {
      const link = new URL('http://127.0.0.1:8766/');
      if (view === 'terminal' || mode === 'replay') {
        link.hash = view === 'terminal' ? 'computer' : 'dial';
        if (active && activeLap) {
          link.searchParams.set('track', active.track);
          link.searchParams.set('lap', activeLap.number);
          link.searchParams.set('t', seek.toFixed(2));
          if (focusedTurn) link.searchParams.set('turn', '14');
        }
      }
      event.currentTarget.href = link.href;
    });
  }

  function openTerminal(event) {
    const entering = view !== 'terminal';
    showView('terminal');
    if (entering && event?.isTrusted) pendingEntryCue = true;
    if (mode !== 'replay' && sessions.length) {
      const preferred = new URLSearchParams(location.search).get('track') || tracksByHash.get(location.hash) || 'Austria';
      const session = sessions.find(item => item.track === preferred) || sessions[0];
      const requestedLap = new URLSearchParams(location.search).get('lap');
      const lap = session.laps.find(item => String(item.number) === requestedLap)
        || session.laps.find(item => item.cues.length) || session.laps[0];
      selectLap(session, lap, pendingEntryCue);
      pendingEntryCue = false;
    } else if (entering && comparison) {
      revealLines([...el('lap-lines').children], pendingEntryCue);
      pendingEntryCue = false;
    }
  }

  function setNotice(text, error = false) {
    el('notice').textContent = text;
    el('notice').classList.toggle('is-error', error);
  }

  function syncMode() {
    el('source-name').textContent = mode === 'demo' ? '仪表演示' : '回放数据';
    el('demo-reset').hidden = mode === 'demo' && !liveView();
    el('timeline-title').textContent = mode === 'demo' ? '演示曲线' : '第 '+activeLap.number+' 圈 · 遥测曲线';
    el('track').textContent = mode === 'demo' ? 'SUZUKA CIRCUIT' : (active?.track || '待载入').toUpperCase();
    timeline.max = duration;
    el('end-time').textContent = timecode(duration);
    if (liveView()) liveLabels();
    el('toggle').disabled = !duration;
    el('restart').disabled = !duration;
    timeline.disabled = !duration;
    highlightSelected();
  }

  function selectLap(session, lap, audible = false) {
    clearScrub();
    setPlaying(false);
    const previousSession = active;
    mode = 'replay';
    active = session;
    activeLap = lap;
    duration = lap.duration;
    if (previousSession !== session) shownLaps = new Set();
    shownLaps.add(lap);
    if (previousSession !== session) {
      const options = session.laps.map((item, index) => new Option('第 ' + item.number + ' 圈', index));
      el('laps').replaceChildren(...options);
    }
    el('laps').value = session.laps.indexOf(lap);
    el('lap-picker').hidden = session.laps.length < 2;
    el('selection').hidden = false;
    el('lap-number').textContent = '第 ' + lap.number + ' 圈';
    const peak = lap.points.reduce((latest, point) => Math.max(latest, point[1]), 0);
    el('peak-speed').textContent = '最高 ' + number.format(peak) + ' km/h';
    el('clip-length').textContent = timecode(duration);
    syncMode();
    drawChart(lap.points);
    renderCues();
    loadMap(lap.points);
    focusedTurn=false;
    const shanghai=session.track==='Shanghai';
    el('view-bend').textContent=shanghai && lap.turn14?'放大 T14':'选点近看';
    el('sector-strip').hidden=!lap.sectorStarts;
    if(lap.sectorStarts) sectorButtons.forEach((button,i)=>{
      button.style.flexGrow=(lap.sectorStarts[i+1]??lap.duration)-lap.sectorStarts[i];
      button.style.flexBasis='0';
      button.title='跳至 S'+(i+1)+' · '+timecode(lap.sectorStarts[i]);
    });
    fullMap.select(session,lap);
    if (physicsMapCode(session.track)) {setMapMode('full');fullMap.reset();}
    if (previousSession!==session) setMapMode('full');
    comparison = mapMode==='bend' ? lineMonitor.build(session.laps,lap,undefined,session.track) : null;
    drawComparison(audible);
    jumpTo(0);
    animateChange();
  }

  function clearScrub() {
    cancelAnimationFrame(scrubFrame);
    scrubFrame = 0;
    resumeAfterSeek = false;
  }

  function endScrub() {
    if (scrubFrame) {
      cancelAnimationFrame(scrubFrame);
      scrubFrame = 0;
      jumpTo(pendingSeek);
    }
    if (resumeAfterSeek && seek < duration) setPlaying(true);
    resumeAfterSeek = false;
  }

  timeline.addEventListener('pointerdown', () => {
    resumeAfterSeek = playing;
    if (playing) setPlaying(false);
  });
  window.addEventListener('pointerup', endScrub);
  window.addEventListener('pointercancel', endScrub);
  timeline.addEventListener('input', () => {
    pendingSeek = Number(timeline.value);
    if (!scrubFrame) scrubFrame = requestAnimationFrame(() => {
      scrubFrame = 0;
      jumpTo(pendingSeek);
    });
  });
  el('toggle').addEventListener('click', () => setPlaying(!playing));
  el('restart').addEventListener('click', () => jumpTo(0));
  el('mode-demo').addEventListener('click', () => showView('cockpit'));
  el('mode-replay').addEventListener('click', openTerminal);
  el('computer-open').addEventListener('click', event => {
    if (view === 'terminal') {
      showView('cockpit');
      return;
    }
    openTerminal(event);
    el('mode-replay').focus({ preventScroll: true });
  });
  el('demo-reset').addEventListener('click', () => {
    showView('cockpit', 'playback');
    startDemo();
  });
  el('live-dial').addEventListener('click', () => showView('cockpit', 'live'));
  el('laps').addEventListener('change', event => {
    selectLap(active, active.laps[Number(event.target.value)], true);
  });
  el('boot').addEventListener('click', () => {
    startBootSequence();
    radioVoice.selfCheck(signalData.check);
  });

  function startDemo() {
    clearCorner();
    clearScrub();
    setPlaying(false);
    mode = 'demo';
    duration = demoDuration;
    el('selection').hidden = true;
    syncMode();
    drawChart(demoTrace);
    renderCues();
    jumpTo(0);
  }
  el('fullscreen').addEventListener('click', async () => {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else await document.documentElement.requestFullscreen();
    } catch {
      setNotice('当前窗口无法切换全屏。', true);
    }
  });
  el('import').addEventListener('click', () => el('file').click());
  el('file').addEventListener('change', async event => {
    const file = event.target.files[0];
    event.target.value = '';
    if (!file) return;
    try {
      const imported = ingest(JSON.parse(await file.text()));
      if (!imported.length) throw new Error('需要包含有效圈速采样的回放 JSON');
      sessions = [...imported, ...sessions];
      renderSessions();
      selectLap(imported[0], imported[0].laps[0], true);
      setNotice('已在浏览器载入 ' + imported.length + ' 个场次。');
    } catch (error) {
      setNotice('无法导入。' + error.message, true);
    }
  });

  const tracksByHash = new Map([
    ['#lines', 'Austria'], ['#lines-monaco', 'Monaco'],
    ['#lines-miami', 'Miami'], ['#lines-shanghai', 'Shanghai'],
  ]);
  function liveLabels() {
    el('source-name').textContent = liveFrame ? '实时遥测' : '等待实时遥测';
    el('track').textContent = liveFrame?.session?.track || '—';
  }

  function displayLive() {
    liveLabels();
    paint(performance.now(), true);
  }

  async function watchTelemetry() {
    for (;;) {
      let next = null;
      try {
        const response = await fetch('./api/live-telemetry?standby=empty', {cache:'no-store', signal:AbortSignal.timeout(1200)});
        if (response.status === 200) {
          const data = await response.json();
          if (data.session && Number.isFinite(data.car?.speed_kph)) {
            next = {...data, tyres:data.tyres || {}, gaps:data.gaps || {}, damage:data.damage || {},
              strategy:{primary_action:'NONE', ...data.strategy}};
          }
        }
      } catch { /* A disconnected race returns to standby. */ }
      const stamp = next?.source_timestamp_ms;
      if (stamp !== liveFrame?.source_timestamp_ms) {
        const previous = liveFrame?.source_timestamp_ms;
        liveFrame = next;
        if (liveView()) {
          updatePedalHistory(next?.car || {}, !previous || !stamp || stamp < previous || stamp - previous > 600);
          displayLive();
        }
        el('cluster').dataset.telemetryStamp = stamp ?? '';
      }
      await new Promise(resolve => setTimeout(resolve, document.hidden || !liveFrame ? 650 : 100));
    }
  }

  const replayDial = location.hash === '#dial';
  showView(tracksByHash.has(location.hash) || location.hash === '#computer' || replayDial ? 'terminal' : 'cockpit');
  startDemo();
  if (local) watchTelemetry();
  draw();
  fetch('./examples.json?v=recorded-resources')
    .then(response => {
      if (!response.ok) throw new Error('没有载入内置回放');
      return response.json();
    })
    .then(async raw => {
      await circuitStore.ready;
      const builtIn = ingest(raw);
      if (!builtIn.length) throw new Error('没有可用圈速');
      sessions.push(...builtIn);
      renderSessions();
      if (view === 'terminal' && mode === 'demo') {
        openTerminal();
        const params = new URLSearchParams(location.search);
        if (active.track==='Shanghai' && activeLap.turn14 && params.get('turn')==='14')
          showBend(activeLap.turn14[1]);
        const time = params.get('t');
        if (time !== null && time.trim() && Number.isFinite(Number(time))) jumpTo(Number(time));
        if (replayDial) showView('cockpit', 'playback');
      }
      else highlightSelected();
      if (mode === 'demo')
        el('dock-map').setAttribute('d', trackProjection(trackRuns(builtIn[0].laps[0].points), 40, 34, 3).map(trackLine).join(' '));
    })
    .catch(() => setNotice('内置回放载入失败。可以导入本地 JSON。', true));
})();
