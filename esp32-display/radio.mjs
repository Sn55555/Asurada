import {execFile} from 'node:child_process';
import {once} from 'node:events';
import {readFile} from 'node:fs/promises';
import {createConnection} from 'node:net';
import {performance} from 'node:perf_hooks';
import {setTimeout as wait} from 'node:timers/promises';
import {promisify} from 'node:util';

const decode = promisify(execFile);
const rate = 16000;
const blockMs = 20;
const blockBytes = rate * blockMs / 1000 * 2;
const maxBytes = rate * 2 * 45;
const speakerBoostDb = Number(process.env.ASURADA_ESP_VOLUME_BOOST_DB || 0);
const peakLimit = 27570; // Leave 1.5 dB of PCM headroom.
const speakerFilter = process.env.ASURADA_ESP_SPEECH_COMPRESS === '1' ? [
  '-af',
  'acompressor=threshold=0.018:ratio=5:attack=1:release=50:makeup=8,' +
  'alimiter=limit=0.84:attack=5:release=50:level=false:latency=true',
] : [];

if (!Number.isFinite(speakerBoostDb) || speakerBoostDb < 0 || speakerBoostDb > 18) {
  throw new Error('ASURADA_ESP_VOLUME_BOOST_DB must be between 0 and 18');
}

export async function loadPcm(path, signal) {
  const {stdout} = await decode(process.env.ASURADA_FFMPEG || 'ffmpeg', [
    '-nostdin', '-v', 'error', '-i', path, '-t', '45.02', ...speakerFilter,
    '-f', 's16le', '-acodec', 'pcm_s16le', '-ac', '1', '-ar', String(rate), '-',
  ], {encoding: 'buffer', maxBuffer: maxBytes + blockBytes * 2, signal, timeout: 5000});
  if (!stdout.length || stdout.length > maxBytes || stdout.length % 2) throw new Error('Invalid radio PCM length');
  if (speakerBoostDb > 0) {
    let peak = 0;
    for (let offset = 0; offset < stdout.length; offset += 2) {
      peak = Math.max(peak, Math.abs(stdout.readInt16LE(offset)));
    }
    const gain = Math.min(10 ** (speakerBoostDb / 20), peakLimit / peak);
    for (let offset = 0; offset < stdout.length; offset += 2) {
      stdout.writeInt16LE(Math.round(stdout.readInt16LE(offset) * gain), offset);
    }
  }
  return stdout;
}

export async function sendPcm(host, pcm, signal, {muted = false} = {}) {
  const voice = createConnection({host, port: 19751, signal});
  voice.setNoDelay(true);
  voice.setTimeout(2500, () => voice.destroy(new Error('Radio timeout')));
  // Register both listeners before pumping PCM. A short response can arrive
  // before the last write callback when running against a local receiver.
  const response = new Promise((resolve, reject) => {
    let bytes = '';
    voice.on('error', reject);
    voice.on('close', () => bytes === 'DONE' ? resolve() : reject(new Error('Radio disconnected')));
    voice.on('data', buffer => {
      bytes += buffer.toString('ascii');
      if (bytes.length >= 4) {
        if (bytes === 'DONE') resolve();
        else reject(new Error('Invalid radio ACK'));
      }
    });
  });
  response.catch(() => {});
  try {
    await once(voice, 'connect', {signal});
    const header = Buffer.alloc(8);
    header.write(muted ? 'MU16' : 'AU16');
    header.writeUInt32LE(pcm.length, 4);
    voice.write(header);
    const start = performance.now();
    for (let offset = 0; offset < pcm.length; offset += blockBytes) {
      const sentDuration = offset / (rate * 2) * 1000;
      const delay = sentDuration - (performance.now() - start) - blockMs;
      if (delay > 0) await wait(delay, undefined, {signal});
      if (voice.destroyed) throw new Error('Radio disconnected');
      if (!voice.write(pcm.subarray(offset, offset + blockBytes))) await once(voice, 'drain', {signal});
    }
    await response;
  } finally {
    voice.destroy();
  }
}

export function followRadio(host, statePath, connected, log, {muted = false} = {}) {
  const subscription = new AbortController();
  let current, seen;

  function stopCurrent() {
    current?.abort();
    current = undefined;
  }

  function start(event) {
    stopCurrent();
    const clip = new AbortController();
    current = clip;
    (async () => {
      try {
        const pcm = await loadPcm(event.path, clip.signal);
        if (Date.now() - event.at_ms > 500) return;
        log({event: 'voice_stream', id: event.id, delay_ms: Date.now() - event.at_ms});
        await sendPcm(host, pcm, clip.signal, {muted});
        log({event: 'voice_verified', id: event.id, bytes: pcm.length, muted});
      } catch (error) {
        if (!clip.signal.aborted) log({event: 'voice_error', id: event.id, error: error.message});
      } finally {
        if (current === clip) current = undefined;
      }
    })();
  }

  (async () => {
    let reported;
    while (!subscription.signal.aborted) {
      try {
        const event = JSON.parse(await readFile(statePath, 'utf8'));
        reported = undefined;
        if (event.event === 'play' && event.id !== seen) {
          seen = event.id;
          const age = Date.now() - event.at_ms;
          if (connected() && typeof event.path === 'string' && age >= 0 && age < 300) start(event);
        } else if ((event.event === 'cancelled' && event.id === seen) || event.event === 'idle') {
          stopCurrent();
        }
      } catch (error) {
        if (error.code !== 'ENOENT' && error.message !== reported) {
          reported = error.message;
          log({event: 'voice_state_error', error: reported});
        }
      }
      if (!connected()) stopCurrent();
      await wait(20, undefined, {signal: subscription.signal});
    }
  })().catch(error => {
    if (!subscription.signal.aborted) log({event: 'voice_state_error', error: error.message});
  });

  return () => {
    subscription.abort();
    stopCurrent();
  };
}
