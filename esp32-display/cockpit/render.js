import {makeHeadRenderer} from './head.js';
import {makeInstrumentRenderer} from './instruments.js';
import {sampleDemo} from './demo-telemetry.js';
import {cbvCenter, paintCBVShell} from './cbv-shell.js';
import motion from './cbv-motion/manifest.js';
import tracedDrawings from './cbv-frames.js';
import {encodeFrame, WIDTH, HEIGHT, FRAME_BYTES} from '/protocol.mjs';

const frameMs = 1001 / 24;
const cbvScreenRadius = 61.5;
const cbvScale = (WIDTH / 2 - 6) / 115;
const cbvX = WIDTH / 2 + (cbvCenter[0] - 110) * cbvScale;
const cbvY = HEIGHT / 2 + (cbvCenter[1] - 84) * cbvScale;
const standby = {session: {position: '—', lap_number: '—'}, car: {}, tyres: {}, damage: {}, gaps: {}, strategy: {}};
const tracks = {};
for (const [name, track] of Object.entries(motion.tracks)) {
  let end = 0;
  const rings = tracedDrawings[name].map(([holds, path, value]) => {
    const start = end;
    end += holds * frameMs * track.slowdown;
    return {start, end, value, path: path ? new Path2D(path) : null};
  });
  tracks[name] = {...track, name, rings, duration: end};
}
function loadTrack(track) {
  if (track.loading) return track.loading;
  const atlas = new Image();
  atlas.src = new URL('./cbv-motion/' + track.name + '.png', import.meta.url).href;
  track.loading = atlas.decode().then(() => { track.atlas = atlas; }).catch(() => {
    // The exact traced vectors remain available while an atlas is unavailable.
  });
  return track.loading;
}
const demoSteps = [];
let demoEnd = 0;
for (const [mode, repeat] of [['boot', 1], ['idle', 3], ['wave', 1], ['analysis', 1], ['interference', 1], ['clear', 1]]) {
  const start = demoEnd;
  demoEnd += tracks[mode].duration * repeat;
  demoSteps.push({mode, start, end: demoEnd});
}
export const demoVoiceOffset = demoSteps.find(step => step.mode === 'wave').start + 80;
export const demoDuration = demoEnd;

function circle(ctx, radius) {
  ctx.beginPath();
  ctx.arc(0, 0, radius, 0, 2 * Math.PI);
}

function drawSubtitle(ctx, subtitle) {
  const text = Array.from(subtitle.replace(/\s+/g, ' ').trim());
  if (!text.length) return;
  const layout = (size) => {
    ctx.font = `500 ${size}px "PingFang SC", "Noto Sans CJK SC", sans-serif`;
    const lines = [];
    let line = '';
    for (const char of text) {
      if (line && ctx.measureText(line + char).width > 235) {
        lines.push(line);
        line = '';
      }
      line += char;
    }
    if (line) lines.push(line);
    return lines;
  };
  let size = 18, lines = layout(size);
  while (lines.length > 3 && size > 14) lines = layout(--size);
  if (lines.length > 3) lines = [...lines.slice(0, 2), lines[2].slice(0, -1) + '…'];
  ctx.fillStyle = '#ededed';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'alphabetic';
  const lineHeight = size + 5;
  lines.forEach((line, i) => ctx.fillText(line, WIDTH / 2, 387 - (lines.length - 1 - i) * lineHeight, 235));
}

function paintCBVTicks() {
  const ticks = document.createElement('canvas');
  ticks.width = WIDTH;
  ticks.height = HEIGHT;
  const ink = ticks.getContext('2d');
  ink.translate(cbvX, cbvY);
  ink.scale(cbvScale, cbvScale);
  for (let i = 0; i < 120; i++) {
    const angle = i * Math.PI / 60 - Math.PI / 2;
    const major = i % 30 === 0;
    const outer = 56;
    const inner = outer - (major ? 6 : i % 5 === 0 ? 3.5 : 2.1);
    ink.beginPath();
    ink.moveTo(Math.cos(angle) * inner, Math.sin(angle) * inner);
    ink.lineTo(Math.cos(angle) * outer, Math.sin(angle) * outer);
    ink.strokeStyle = major ? '#f7faff' : '#d0d9ea';
    ink.lineWidth = major ? 1.5 : .75;
    ink.stroke();
  }
  return ticks;
}

export async function createRenderer() {
  loadTrack(tracks.wave);
  loadTrack(tracks.boot);
  await loadTrack(tracks.idle);
  const canvas = document.createElement('canvas');
  canvas.width = WIDTH;
  canvas.height = HEIGHT;
  const ctx = canvas.getContext('2d', {willReadFrequently: true});
  ctx.imageSmoothingQuality = 'high';
  const drawMain = makeInstrumentRenderer(ctx, WIDTH / 2, HEIGHT / 2, WIDTH / 2 - 2);
  const head = document.createElement('canvas');
  head.width = 948;
  head.height = 405;
  const renderHead = makeHeadRenderer(head);
  const cbvBezel = document.createElement('canvas');
  cbvBezel.width = WIDTH;
  cbvBezel.height = HEIGHT;
  paintCBVShell(cbvBezel, cbvX, cbvY, cbvScale);
  const cbvTicks = paintCBVTicks();
  const headLevels = [0, 0, 0, 0, 0];
  let lastPaint = performance.now(), lastStoredPage;
  let trackName, trackStart = lastPaint, waveScale = 1;
  let previous;
  const pixels = [new Uint8Array(FRAME_BYTES), new Uint8Array(FRAME_BYTES)];

  function renderCBV(now, dt, active, level, demoAge, bootAge) {
    const step = demoAge === null ? null : demoSteps.find(item => demoAge < item.end);
    const mode = step?.mode ?? (active ? 'wave' : bootAge < tracks.boot.duration ? 'boot' : 'idle');
    const track = tracks[mode];
    loadTrack(track);
    if (step) {
      const upcoming = demoSteps[demoSteps.indexOf(step) + 1];
      if (upcoming && step.end - demoAge < 2000) loadTrack(tracks[upcoming.mode]);
    }
    if (mode !== trackName) {
      trackStart = now;
      trackName = mode;
    }
    const elapsed = step ? demoAge - step.start : mode === 'boot' ? bootAge : now - trackStart;
    const waveLead = 6 * frameMs;
    const waveEnd = track.duration - 10 * frameMs;
    let playhead = Math.max(0, elapsed) % track.duration;
    if (!step && mode === 'wave' && elapsed >= waveEnd) {
      playhead = waveLead + (elapsed - waveEnd) % (waveEnd - waveLead);
    }
    const index = Math.max(0, track.rings.findIndex(({end}) => playhead < end));
    const ring = track.rings[index];
    const next = track.rings[index + 1]?.value ?? ring.value;
    const alpha = ring.value + (next - ring.value) * (playhead - ring.start) / (ring.end - ring.start);

    ctx.drawImage(cbvBezel, 0, 0);
    ctx.globalAlpha = alpha;
    ctx.drawImage(cbvTicks, 0, 0);
    ctx.globalAlpha = 1;

    const target = .48 + .62 * level;
    waveScale = mode === 'wave'
      ? waveScale + (target - waveScale) * (1 - Math.exp(-dt / (target > waveScale ? 22 : 56)))
      : 1;
    const {size, columns, span, rate} = motion;
    const frame = Math.min(track.count - 1, Math.floor(playhead * rate / 1000));
    ctx.save();
    ctx.translate(cbvX, cbvY);
    ctx.scale(cbvScale, cbvScale);
    circle(ctx, cbvScreenRadius);
    ctx.clip();
    ctx.scale(1, waveScale);
    ctx.imageSmoothingQuality = 'low';
    if (track.atlas) {
      ctx.drawImage(track.atlas, frame % columns * size, Math.floor(frame / columns) * size,
        size, size, -span / 2, -span / 2, span, span);
    } else if (ring.path) {
      ctx.strokeStyle = '#fff0fd';
      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';
      ctx.lineWidth = mode === 'interference' ? 1.12 : .94;
      ctx.stroke(ring.path);
    }
    ctx.restore();
  }

  return {
    reset() {
      previous = null;
      lastStoredPage = undefined;
      trackName = undefined;
    },
    canvas,
    capture({page, sequence, label, voice, payload, demoAge = null, bootAge = Infinity,
      subtitle = '', audioNotice = ''}) {
      const now = performance.now();
      const dt = Math.max(0, Math.min(150, now - lastPaint));
      lastPaint = now;
      ctx.fillStyle = '#000';
      ctx.fillRect(0, 0, WIDTH, HEIGHT);
      ctx.save();
      ctx.translate(WIDTH / 2, HEIGHT / 2);
      circle(ctx, WIDTH / 2);
      ctx.clip();
      ctx.translate(-WIDTH / 2, -HEIGHT / 2);

      for (const [i, target] of voice.levels.entries()) {
        const response = target > headLevels[i] ? 20 : 80;
        headLevels[i] += (target - headLevels[i]) * (1 - Math.exp(-dt / response));
        if (headLevels[i] < .004) headLevels[i] = 0;
      }

      if (page === 0) {
        const main = demoAge === null ? payload : sampleDemo(demoAge / 1000 % 28);
        const model = main ? Object.fromEntries(Object.entries(standby)
          .map(([key, defaults]) => [key, {...defaults, ...main[key]}])) : standby;
        drawMain(model, now);
        const timestamp = Number(payload?.source_timestamp_ms || payload?.timestamp_ms || 0);
        const status = label || (Date.now() - timestamp > 2500 ? 'NO LIVE DATA' : '');
        if (status) {
          ctx.fillStyle = '#d9ad73';
          ctx.font = 'bold 11px Arial';
          ctx.textAlign = 'center';
          ctx.fillText(status, WIDTH / 2, 443);
        }
      } else if (page === 1) {
        renderHead(headLevels, now, voice.active || headLevels[0] > .014);
        const width = WIDTH + 3;
        const height = width * head.height / head.width;
        ctx.drawImage(head, (WIDTH - width) / 2, (HEIGHT - height) / 2, width, height);
        drawSubtitle(ctx, subtitle);
        if (audioNotice) {
          ctx.fillStyle = '#eeb081';
          ctx.font = '500 14px "PingFang SC", "Noto Sans CJK SC", sans-serif';
          ctx.textAlign = 'center';
          ctx.fillText(audioNotice, WIDTH / 2, 411, 200);
        }
      } else {
        renderCBV(now, dt, voice.active, voice.levels[0], demoAge, bootAge);
      }
      ctx.restore();

      const rgba = ctx.getImageData(0, 0, WIDTH, HEIGHT).data;
      const out = pixels[previous === pixels[0] ? 1 : 0];
      for (let i = 0, j = 0; i < rgba.length; i += 4, j += 2) {
        const color = ((rgba[i] & 248) << 8) | ((rgba[i + 1] & 252) << 3) | (rgba[i + 2] >>> 3);
        out[j] = color & 255;
        out[j + 1] = color >>> 8;
      }
      const packet = encodeFrame(out, lastStoredPage === page ? previous : null, sequence, page);
      previous = out;
      lastStoredPage = page;
      let bytes = '';
      for (let i = 0; i < packet.length; i += 8192) {
        bytes += String.fromCharCode(...packet.subarray(i, i + 8192));
      }
      return btoa(bytes);
    }
  };
}
