(() => {
  const dock = document.getElementById('cbv-dock');
  const screen = document.getElementById('cbv-screen');
  const demoButton = document.getElementById('cbv-demo');
  const status = document.getElementById('cbv-state');
  const context = screen.getContext('2d');
  const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');
  const center = [103, 94];
  const fullTurn = Math.PI * 2;
  const shell = document.createElement('canvas');
  shell.width = screen.width;
  shell.height = screen.height;
  const metal = shell.getContext('2d');
  metal.scale(2, 2);
  const dial = document.createElement('canvas');
  dial.width = screen.width;
  dial.height = screen.height;
  const tickInk = dial.getContext('2d');
  tickInk.scale(2, 2);

  function gradient(ctx, x, y, x2, y2, stops) {
    const paint = ctx.createLinearGradient(x, y, x2, y2);
    for (const [position, color] of stops) paint.addColorStop(position, color);
    return paint;
  }

  function disc(ctx, x, y, radius, fill, stroke, width = 1) {
    ctx.beginPath();
    ctx.arc(x, y, radius, 0, fullTurn);
    if (fill) {
      ctx.fillStyle = fill;
      ctx.fill();
    }
    if (stroke) {
      ctx.lineWidth = width;
      ctx.strokeStyle = stroke;
      ctx.stroke();
    }
  }

  function paintShell() {
    const body = new Path2D('M24 11 H81 Q89 11 96 20 H105 C146 20 178 51 178 92 C178 134 146 163 104 163 C67 163 37 138 32 101 L18 95 Q13 93 13 85 V27 Q13 13 24 11 Z');
    metal.lineJoin = 'round';
    metal.fillStyle = '#080d0e';
    metal.save();
    metal.translate(1, 4);
    metal.fill(body);
    metal.restore();
    metal.fillStyle = gradient(metal, 30, 10, 160, 158, [[0, '#f1f0df'], [.42, '#d9e4d8'], [.76, '#aabcb2'], [1, '#eef0dc']]);
    metal.fill(body);
    metal.lineWidth = 2.2;
    metal.strokeStyle = '#303c3c';
    metal.stroke(body);

    const bezel = gradient(metal, 68, 24, 135, 151, [[0, '#a7c2bc'], [.28, '#dbe6d7'], [.55, '#607e77'], [.83, '#cdd9ce'], [1, '#abc5b9']]);
    disc(metal, ...center, 66.5, bezel, '#4e5e5a', 1.4);
    for (const angle of [-1.21, -.25, .58, 1.98, 2.62]) {
      metal.beginPath();
      metal.arc(...center, 64.6, angle - .055, angle + .055);
      metal.strokeStyle = '#172322';
      metal.lineWidth = 4.3;
      metal.stroke();
    }
    const glass = metal.createRadialGradient(91, 72, 5, ...center, 64);
    glass.addColorStop(0, '#1a2331');
    glass.addColorStop(.78, '#101721');
    glass.addColorStop(1, '#070e16');
    disc(metal, ...center, 61.5, glass, '#18282a', 2.4);
    disc(metal, ...center, 59.3, null, '#a1c3ca52');
    metal.fillStyle = '#283d46';
    metal.font = '900 17px Arial, sans-serif';
    metal.fillText('CB·V', 53, 29);

    disc(metal, 36, 40, 11.2, '#667b72', '#485753');
    disc(metal, 36, 40, 8.1, '#081013', '#222e2c');
    disc(metal, 35, 39, 3.3, '#c9dbd0', '#a5b9ae');
    disc(metal, 34, 64, 5.9, '#213330', '#74867e');
    disc(metal, 34, 64, 2.6, '#d8ddc9');

    const warning = new Path2D('M179 69 H207 L192 91 Z');
    metal.fillStyle = '#ddbf5f';
    metal.fill(warning);
    metal.fillStyle = '#ac5140';
    metal.fill(new Path2D('M195 61 L203 65 L194 77 L199 80 L190 86 L186 76 L191 77 Z'));

    disc(metal, 189, 126, 23, '#313c3a', '#060b0c', 2);
    disc(metal, 189, 125, 19.5, bezel, '#a1b0a2');
    disc(metal, 189, 125, 15, '#101a17', '#41534d', 1.4);
    disc(metal, 189, 125, 11, gradient(metal, 181, 115, 196, 135, [[0, '#93c452'], [.5, '#598b41'], [1, '#294e29']]), '#709561');
    metal.beginPath();
    metal.moveTo(184, 132);
    metal.lineTo(194, 118);
    metal.strokeStyle = '#d5e4b9b0';
    metal.lineWidth = 2;
    metal.stroke();
  }

  function paintTicks() {
    tickInk.save();
    tickInk.translate(...center);
    tickInk.shadowBlur = 5;
    tickInk.shadowColor = '#cae9ff8c';
    for (let i = 0; i < 120; i++) {
      const angle = i * fullTurn / 120 - Math.PI / 2;
      const major = i % 30 === 0;
      const outer = 56;
      const inner = outer - (major ? 6 : i % 5 === 0 ? 3.5 : 2.1);
      tickInk.beginPath();
      tickInk.moveTo(Math.cos(angle) * inner, Math.sin(angle) * inner);
      tickInk.lineTo(Math.cos(angle) * outer, Math.sin(angle) * outer);
      tickInk.strokeStyle = major ? '#f7faff' : '#d0d9ea';
      tickInk.lineWidth = major ? 1.5 : .75;
      tickInk.stroke();
    }
    tickInk.restore();
  }

  const sourceFrameMs = 1001 / 24;
  const clips = Object.fromEntries(Object.entries(cbvFrames).map(([mode, drawings]) => {
    let duration = 0;
    const frames = drawings.map(([holds, outline, ring]) => {
      const start = duration;
      duration += holds * sourceFrameMs;
      return { start, end: duration, shape: outline ? new Path2D(outline) : null, ring };
    });
    const { count, slowdown } = cbvMotion.tracks[mode];
    const atlas = new Image();
    atlas.src = `./cbv-motion/${mode}.png?v=half-speed`;
    return [mode, { duration: duration * slowdown, frames, count, slowdown, atlas }];
  }));

  let demoDuration = 0;
  const sequence = [
    ['boot', '启动', 1],
    ['idle', '待命', 3],
    ['wave', '语音', 1],
    ['analysis', '运算', 1],
    ['interference', '干扰', 1],
    ['clear', '中心清空', 1],
  ].map(([mode, label, repeats]) => {
    const start = demoDuration;
    demoDuration += clips[mode].duration * repeats;
    return { mode, label, start, end: demoDuration };
  });

  paintShell();
  paintTicks();

  let bootStart = performance.now();
  let demoStart = null;
  let demoPending = false;
  let demoRequest = 0;
  let modeStart = bootStart;
  let previousMode;
  let previousDrawing;
  let previousScale;
  let previousSpriteFrame;
  let previousRing;
  let voiceScale = 1;
  let previousTime = bootStart;
  const demoWaveStart = sequence.find(({ mode }) => mode === 'wave').start;

  function setDemoButton(active) {
    demoButton.setAttribute('aria-pressed', String(active));
    demoButton.textContent = active ? '停止自检' : '动效自检';
  }

  function stopDemo() {
    demoRequest++;
    demoStart = null;
    demoPending = false;
    radioVoice.endDemo();
    setDemoButton(false);
  }

  demoButton.addEventListener('click', async () => {
    if (demoStart !== null || demoPending) {
      stopDemo();
      return;
    }
    const request = ++demoRequest;
    demoPending = true;
    setDemoButton(true);
    const origin = await radioVoice.beginDemo(demoWaveStart + 80);
    if (request !== demoRequest) return;
    demoPending = false;
    demoStart = origin ?? performance.now();
  });
  document.getElementById('boot').addEventListener('click', () => {
    bootStart = performance.now();
  });

  function draw(now) {
    requestAnimationFrame(draw);
    const voice = radioVoice.monitorSignal();
    const bootAge = now - bootStart;
    const demoAge = demoStart === null ? Infinity : now - demoStart;
    const step = sequence.find(({ end }) => demoAge < end);
    if (!step && demoStart !== null) stopDemo();

    const mode = step?.mode ?? (voice.speaking ? 'wave' : bootAge < clips.boot.duration ? 'boot' : 'idle');
    const label = step?.label ?? (voice.speaking ? '播报' : mode === 'boot' ? '启动' : '待命');
    if (mode !== previousMode) {
      previousMode = mode;
      modeStart = now;
      dock.dataset.mode = mode;
    }
    if (status.textContent !== label) status.textContent = label;

    const { duration, frames, count, slowdown, atlas } = clips[mode];
    const time = step ? demoAge - step.start : mode === 'boot' ? bootAge : now - modeStart;
    const liveWave = !step && mode === 'wave';
    const waveLead = 6 * sourceFrameMs;
    const waveEnd = duration - 10 * sourceFrameMs;
    let playhead = Math.max(0, time) % duration;
    if (liveWave && time >= waveEnd) {
      // Keep long broadcasts in the waveform instead of replaying the return to the wireframe.
      playhead = waveLead + (time - waveEnd) % (waveEnd - waveLead);
    } else if (!step && reducedMotion.matches && mode === 'idle') {
      playhead = 0;
    }
    const sourceTime = playhead / slowdown;
    const drawingIndex = frames.findIndex(({ end }) => sourceTime < end);
    const drawing = frames[Math.max(0, drawingIndex)] ?? frames[frames.length - 1];
    const next = frames[drawingIndex + 1] ?? drawing;
    const blend = Math.min(1, Math.max(0, (sourceTime - drawing.start) / (drawing.end - drawing.start)));
    const ring = drawing.ring + (next.ring - drawing.ring) * blend;
    const spriteFrame = atlas.complete && atlas.naturalWidth
      ? Math.min(count - 1, Math.floor(playhead * cbvMotion.rate / 1000))
      : -1;
    const delta = Math.min(60, Math.max(0, now - previousTime));
    previousTime = now;
    if (mode === 'wave') {
      const target = .48 + .62 * voice.level;
      const response = target > voiceScale ? 22 : 56;
      voiceScale += (target - voiceScale) * (1 - Math.exp(-delta / response));
    } else {
      voiceScale = 1;
    }
    if (drawing === previousDrawing && spriteFrame === previousSpriteFrame
        && Math.abs(voiceScale - previousScale) < .003 && Math.abs(ring - previousRing) < .004) return;
    previousDrawing = drawing;
    previousSpriteFrame = spriteFrame;
    previousScale = voiceScale;
    previousRing = ring;

    context.setTransform(1, 0, 0, 1, 0, 0);
    context.clearRect(0, 0, screen.width, screen.height);
    context.drawImage(shell, 0, 0);
    context.globalAlpha = ring;
    context.drawImage(dial, 0, 0);
    context.globalAlpha = 1;

    context.save();
    context.scale(2, 2);
    context.translate(...center);
    context.scale(1, voiceScale);
    context.shadowBlur = 3.4;
    context.shadowColor = '#e4ccf6';
    if (spriteFrame >= 0) {
      const { size, columns, span } = cbvMotion;
      const column = spriteFrame % columns;
      const row = Math.floor(spriteFrame / columns);
      context.drawImage(atlas, column * size, row * size, size, size, -span / 2, -span / 2, span, span);
    } else if (drawing.shape) {
      context.strokeStyle = '#fff0fd';
      context.lineCap = 'round';
      context.lineJoin = 'round';
      context.lineWidth = mode === 'interference' ? 1.12 : .9;
      context.stroke(drawing.shape);
    }
    context.restore();
  }

  requestAnimationFrame(draw);
})();
