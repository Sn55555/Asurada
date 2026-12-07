import {createRequire} from 'node:module';
import {existsSync} from 'node:fs';
import {readFile, writeFile} from 'node:fs/promises';
import {Socket} from 'node:net';
import {setTimeout as wait} from 'node:timers/promises';
import {fileURLToPath} from 'node:url';
import path from 'node:path';
import {followRadio, loadPcm, sendPcm} from './radio.mjs';
import {createHeadConversation} from './head-voice.mjs';
import {compressFrame} from './transport.mjs';
import {discoverHead} from './discovery.mjs';
import {authenticateHead, readPairingKey} from './head-pairing.mjs';

const require = createRequire(import.meta.url);
const {chromium} = require(process.env.ASURADA_PLAYWRIGHT || 'playwright');
const dir = path.dirname(fileURLToPath(import.meta.url));
const root = path.dirname(dir);
const args = process.argv.slice(2);
function arg(name, fallback) {
  const index = args.indexOf(name);
  return index < 0 ? fallback : args[index + 1];
}
const runtime = process.env.ASURADA_RUNTIME_DIR || path.join(root, 'asurada-core/runtime_logs');
const feed = path.resolve(arg('--feed', path.join(runtime, 'dashboard/live_payload.json')));
const voicePath = path.resolve(arg('--voice-state', path.join(path.dirname(feed), 'display_voice.json')));
const fps = Number(arg('--fps', '24'));
const preview = arg('--preview', null);
const label = arg('--label', '');
const demo = args.includes('--demo');
const headVoice = args.includes('--head-voice');
const configuredHost = arg('--host', headVoice ? null : '192.168.4.1');
if (demo && headVoice) throw Error('--demo and --head-voice are mutually exclusive');
const muted = args.includes('--mute');
const pages = ['main', 'head', 'cbv'];
const previewPage = pages.indexOf(arg('--page', headVoice ? 'head' : 'main'));
if (!Number.isFinite(fps) || fps <= 0 || fps > 60 || previewPage < 0) {
  throw Error('Use --fps 1..60 and --page main|head|cbv');
}
const demoPath = path.join(dir, 'cockpit/cbv-demo-ja.mp3');
const idleVoice = {active: false, levels: [0, 0, 0, 0, 0]};
const log = event => console.log(JSON.stringify(event));

const files = new Map([
  ['/protocol.mjs', path.join(dir, 'protocol.mjs')],
  ...['render.js', 'head.js', 'instruments.js', 'demo-telemetry.js', 'cbv-shell.js', 'cbv-frames.js', 'cbv-motion/manifest.js',
    ...['boot', 'idle', 'wave', 'analysis', 'interference', 'clear'].map(mode => 'cbv-motion/' + mode + '.png'),
  ].map(name => ['/cockpit/' + name, path.join(dir, 'cockpit', name)]),
]);
let sample = null;
const rendererOrigin = 'http://asurada-display.invalid';
async function serveRenderer(route) {
  try {
    const name = new URL(route.request().url()).pathname;
    if (name === '/') {
      await route.fulfill({contentType: 'text/html; charset=utf-8',
        body: '<!doctype html><title>Asurada ESP display renderer</title>'});
    } else if (files.has(name)) {
      await route.fulfill({path: files.get(name),
        contentType: name.endsWith('.png') ? 'image/png' : 'application/javascript'});
    } else {
      await route.fulfill({status: 404});
    }
  } catch {
    await route.abort().catch(() => {});
  }
}

let browser, socket, stopRadio, connection, demoRadio;
async function shutdown() {
  connection?.abort();
  socket?.destroy();
  stopRadio?.();
  await browser?.close();
}
for (const [signal, code] of [['SIGINT', 130], ['SIGTERM', 143]]) {
  process.once(signal, () => { shutdown().finally(() => process.exit(code)); });
}

function connect(host) {
  socket = new Socket();
  socket.setNoDelay(true);
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => socket.destroy(Error('Connection timeout')), 4000);
    function fail(error) {
      clearTimeout(timer);
      reject(error);
    }
    socket.once('error', fail);
    socket.connect(19750, host, () => {
      clearTimeout(timer);
      // Keep the one-time error listener armed until a later error or GC.
      // It also handles socket errors between frame transactions.
      resolve();
    });
  });
}

function exchange(packet, sequence) {
  return new Promise((resolve, reject) => {
    const current = socket;
    let received = Buffer.alloc(0);
    const timer = setTimeout(() => finish(Error('ACK timeout')), 3000);
    function finish(error, value) {
      clearTimeout(timer);
      current.off('data', onData);
      current.off('error', onError);
      current.off('close', onClose);
      if (error) reject(error);
      else resolve(value);
    }
    function onError(error) { finish(error); }
    function onClose() { finish(Error('Disconnected')); }
    function onData(data) {
      received = Buffer.concat([received, data]);
      if (received.length < 28) return;
      if (received.length !== 28 || received.toString('ascii', 0, 4) !== 'ACK2' ||
          received.readUInt32LE(4) !== sequence >>> 0 || received.readUInt32LE(8) !== packet.readUInt32LE(12) ||
          received.readUInt32LE(16) >= pages.length) {
        finish(Error('Invalid frame ACK'));
        return;
      }
      finish(null, {
        page: received.readUInt32LE(16),
        drawMs: received.readUInt32LE(12),
        voice: {active: !!received[20], levels: Array.from(received.subarray(21, 26), n => n / 63)},
        displayed: !!(received[26] & 1),
        autoMic: !!(received[26] & 0x80),
        listening: !!(received[26] & 2),
        speaking: !!(received[26] & 4),
        micPaused: !!(received[26] & 8),
        radioReady: !!(received[27] & 1),
        micReady: !!(received[27] & 2),
        micRequested: !!(received[27] & 4),
        volume: received[27] & 0x80 ? ((received[27] >>> 3) & 15) * 10 : null,
      });
    }
    if (current.destroyed) {
      finish(Error('Disconnected'));
      return;
    }
    current.on('data', onData);
    current.once('error', onError);
    current.once('close', onClose);
    current.write(packet);
  });
}

try {
  const pairingKey = headVoice && !preview ? await readPairingKey() : null;
  const bundled = chromium.executablePath();
  const options = process.env.ASURADA_CHROMIUM ? {executablePath: process.env.ASURADA_CHROMIUM}
    : process.platform === 'darwin' && !existsSync(bundled) &&
      existsSync('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome') ? {channel: 'chrome'} : {};
  browser = await chromium.launch({headless: true, ...options});
  const view = await browser.newPage({viewport: {width: 600, height: 600}});
  await view.route(rendererOrigin + '/**', serveRenderer);
  await view.goto(rendererOrigin + '/');
  const timings = await view.evaluate(async () => {
    const {createRenderer, demoVoiceOffset, demoDuration} = await import('/cockpit/render.js');
    window.cockpitDevice = await createRenderer();
    return {demoVoiceOffset, demoDuration};
  });

  async function capture(options) {
    if (options.page === 0) {
      try {
        sample = JSON.parse(await readFile(feed, 'utf8'));
      } catch {
        // Retain the last valid snapshot until the source is available again.
      }
    }
    return Buffer.from(await view.evaluate(settings => cockpitDevice.capture(settings), {
      ...options, payload: options.page === 0 ? sample : null,
    }), 'base64');
  }

  if (preview) {
    await capture({page: previewPage, sequence: 0, label, voice: idleVoice, subtitle: arg('--subtitle', ''),
      demoAge: demo ? (previewPage === 0 ? 7000 : 0) : null});
    const png = await view.evaluate(() => cockpitDevice.canvas.toDataURL('image/png').split(',')[1]);
    await writeFile(preview, Buffer.from(png, 'base64'));
  } else {
    const demoPcm = demo ? await loadPcm(demoPath) : null;
    let ready = false, sequence = 0;
    if (!demo && !headVoice) stopRadio = followRadio(configuredHost, voicePath, () => ready && !socket?.destroyed, log, {muted});
    for (;;) {
      try {
        const {host, via} = configuredHost ? {host: configuredHost, via: 'explicit'} : await discoverHead();
        await connect(host);
        if (pairingKey) await authenticateHead(socket, pairingKey);
        const conversation = headVoice ? createHeadConversation(host, log, {muted}) : null;
        connection = new AbortController();
        const {signal} = connection;
        await view.evaluate(() => cockpitDevice.reset());
        log({event: 'connected', host, via, mode: headVoice ? 'head-voice' : demo ? 'demo' : 'live', muted});
        const started = Date.now();
        let activePage = headVoice ? 1 : 0, shown, reportedVoice = false, voice = idleVoice;
        let audioStatus, volume, micState;
        let periodStart = started, periodFrames = 0;
        while (!socket.destroyed) {
          const at = Date.now();
          const age = at - started;
          const demoAge = demo && age < timings.demoDuration ? age : null;
          const packet = compressFrame(await capture({
            page: activePage, sequence: ++sequence, label: demo ? 'DEMO' : label, voice, demoAge, bootAge: age,
            subtitle: micState?.speaking ? '正在听…' : conversation?.subtitle,
            audioNotice: conversation && (micState?.micPaused ? '麦克风已暂停 · 轻点恢复'
              : micState && !micState.autoMic ? '请更新 ESP 固件'
              : micState && !micState.micReady ? '板载麦克风未就绪'
              : micState && !micState.radioReady ? '板载扬声器未就绪'
              : conversation.notice || (muted || volume === 0 ? '扬声器已静音'
              : micState?.listening && !conversation.busy ? '麦克风已就绪 · 直接说话' : '')),
          }));
          if (micState?.autoMic && micState.micReady && micState.radioReady &&
              !micState.micPaused && conversation?.wantsMic) {
            packet.writeUInt32LE((packet.readUInt32LE(20) | 0x80000000) >>> 0, 20);
          }
          const captured = Date.now();
          const ack = await exchange(packet, sequence);
          ready = ack.radioReady && !demo;
          if (conversation) {
            micState = ack;
            conversation.observePlayback(ack.voice);
            const status = Number(ack.radioReady) | (Number(ack.micReady) << 1);
            if (status !== audioStatus) {
              audioStatus = status;
              log({event: 'head_hardware', microphone: ack.micReady, speaker: ack.radioReady, auto_mic: ack.autoMic, page: ack.page});
            }
            if (ack.volume !== volume) {
              volume = ack.volume;
              if (volume !== null) log({event: 'head_volume', percent: volume});
            }
            if (ack.autoMic && ack.micRequested && ack.micReady && ack.radioReady && !ack.micPaused) void conversation.start(signal);
          }
          if (demo && ack.radioReady && !demoRadio) {
            demoRadio = wait(Math.max(0, timings.demoVoiceOffset - age), undefined, {signal})
              .then(() => sendPcm(host, demoPcm, signal, {muted}))
              .then(() => log({event: 'voice_verified', id: 'demo-ja', bytes: demoPcm.length, muted}))
              .catch(error => {
                if (!signal.aborted) log({event: 'voice_error', id: 'demo-ja', error: error.message});
              });
          }
          if (ack.displayed) periodFrames++;
          if (ack.displayed && shown !== activePage) {
            shown = activePage;
            log({event: 'page_drawn', page: pages[shown], sequence, bytes: packet.length, crc: packet.readUInt32LE(12)});
          }
          activePage = headVoice ? 1 : ack.page;
          voice = ack.voice;
          if (voice.active !== reportedVoice) {
            reportedVoice = voice.active;
            log({event: 'device_voice', active: reportedVoice, levels: voice.levels});
          }
          if (at - periodStart > 2400) {
            const rate = Number((periodFrames * 1000 / (Date.now() - periodStart)).toFixed(2));
            log({event: 'frame_verified', page: pages[shown], sequence, bytes: packet.length, latency_ms: Date.now() - at,
              capture_ms: captured - at,
              draw_ms: ack.drawMs, fps: rate, source_timestamp_ms: sample?.source_timestamp_ms, audio_ready: ack.radioReady});
            periodStart = Date.now();
            periodFrames = 0;
          }
          const remaining = 1000 / fps - (Date.now() - at);
          if (remaining > 1) await wait(remaining);
        }
      } catch (error) {
        log({event: 'reconnect', error: error.message});
      } finally {
        ready = false;
        connection?.abort();
        demoRadio = null;
        socket?.destroy();
      }
      await wait(1000);
    }
  }
} finally {
  await shutdown();
}
