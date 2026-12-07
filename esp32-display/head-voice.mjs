import {execFile} from 'node:child_process';
import {mkdtemp, rm, writeFile} from 'node:fs/promises';
import {createConnection} from 'node:net';
import {homedir, tmpdir} from 'node:os';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {promisify} from 'node:util';
import {loadPcm, sendPcm} from './radio.mjs';

const exec = promisify(execFile);
const helper = fileURLToPath(new URL('head_voice.py', import.meta.url));
const python = fileURLToPath(new URL('../asurada-core/.venv/bin/python', import.meta.url));
const voicePython = join(homedir(), '.asurada/voice/asurada-zh-v1/.venv/bin/python');
const bytesPerSecond = 32000;
const blockLength = 640;
const maxBytes = bytesPerSecond * 20;

export async function readMic(stream) {
  const parts = [];
  let pending = Buffer.alloc(0), opened = false, total = 0;
  for await (const chunk of stream) {
    pending = Buffer.concat([pending, chunk]);
    if (!opened) {
      if (pending.length < 4) continue;
      if (pending.toString('ascii', 0, 4) !== 'MI16') throw Error('Invalid microphone header');
      pending = pending.subarray(4);
      opened = true;
    }
    while (pending.length >= 2) {
      const n = pending.readUInt16LE();
      if (!n) {
        if (pending.length !== 2) throw Error('Unexpected microphone trailer');
        return Buffer.concat(parts, total);
      }
      if (n !== blockLength || total + n > maxBytes) throw Error('Invalid microphone block length');
      if (pending.length < n + 2) break;
      total += n;
      parts.push(pending.subarray(2, n + 2));
      pending = pending.subarray(n + 2);
    }
  }
  throw Error('Microphone disconnected before end of recording');
}

export function makeWav(pcm) {
  const header = Buffer.alloc(44);
  header.write('RIFF');
  header.writeUInt32LE(pcm.length + 36, 4);
  header.write('WAVEfmt ', 8);
  header.writeUInt32LE(16, 16);
  header.writeUInt16LE(1, 20);
  header.writeUInt16LE(1, 22);
  header.writeUInt32LE(16000, 24);
  header.writeUInt32LE(bytesPerSecond, 28);
  header.writeUInt16LE(2, 32);
  header.writeUInt16LE(16, 34);
  header.write('data', 36);
  header.writeUInt32LE(pcm.length, 40);
  return Buffer.concat([header, pcm]);
}

export function prepareReplyPcm(pcm) {
  if (!pcm.length || pcm.length % 2) throw Error('Invalid reply PCM');
  const samples = pcm.length / 2;
  let peak = 0, squares = 0;
  for (let i = 0; i < pcm.length; i += 2) {
    const sample = pcm.readInt16LE(i);
    peak = Math.max(peak, Math.abs(sample));
    squares += sample * sample;
  }
  if (peak < 32) throw Error('Synthesized reply contains no usable audio');
  // Lift very quiet replies, never amplify a clip past 55% peak or by more than 12 dB.
  const gain = Math.max(1, Math.min(10 ** (12 / 20), (32767 * .55) / peak));
  if (gain > 1) {
    for (let i = 0; i < pcm.length; i += 2) pcm.writeInt16LE(Math.round(pcm.readInt16LE(i) * gain), i);
  }
  return {peak: Math.round(peak * gain), rms: Math.round(Math.sqrt(squares / samples) * gain),
    gainDb: Number((20 * Math.log10(gain)).toFixed(1))};
}

async function record(host, signal) {
  const mic = createConnection({host, port: 19751, signal});
  mic.setNoDelay(true);
  mic.setTimeout(2200, () => mic.destroy(Error('Microphone timed out')));
  mic.on('connect', () => mic.write('MI16\x00\x00\x00\x00'));
  try {
    return await readMic(mic);
  } finally {
    mic.destroy();
  }
}

export function createSubtitleCue(reveal) {
  let queued = null;
  function publish(trigger) {
    if (queued === null) return;
    const text = queued;
    queued = null;
    reveal(text, trigger);
  }
  return {
    queue(text) { queued = text; },
    observe(voice) {
      // The board reports this meter after queuing a PCM block on I²S.
      // Ignore active-but-silent blocks at the start of a clip.
      if (voice.active && voice.levels.some(level => level > 0)) publish('device_voice');
    },
    complete() { publish('device_done'); },
    cancel() { queued = null; },
  };
}

export function createHeadConversation(host, log, {muted} = {}) {
  let subtitle = '', notice = '', busy = false, receiving = false;
  let pending = null, previousQuestion = '';
  const history = [];
  const captionCue = createSubtitleCue((text, trigger) => {
    subtitle = text;
    log({event: 'head_subtitle_released', trigger});
  });

  async function start(signal) {
    if (busy || signal.aborted) return;
    busy = true;
    notice = '';
    let directory, stage = '录音';
    try {
      receiving = true;
      subtitle = '正在识别…';
      const pcm = await record(host, signal);
      receiving = false;
      log({event: 'mic_recorded', bytes: pcm.length});
      if (pcm.length < bytesPerSecond * .3) {
        subtitle = '录音太短，再试一次。';
        return;
      }
      stage = '识别';
      directory = await mkdtemp(join(tmpdir(), 'asurada-head-'));
      const input = join(directory, 'input.wav'), output = join(directory, 'reply.wav');
      await writeFile(input, makeWav(pcm), {mode: 0o600});
      const localPython = process.env.ASURADA_HEAD_PYTHON || python;
      const run = (interpreter, args, timeout) => exec(interpreter, [helper, ...args], {signal, timeout});
      const heard = JSON.parse((await run(localPython, ['hear',
        JSON.stringify({path: input, pending, previous_question: previousQuestion})], 46000)).stdout);
      log({event: 'head_asr', engine: 'apple-speech', status: heard.status,
        resolution: heard.resolution, candidates: heard.candidate_count,
        error_code: heard.error_code, error_domain: heard.error_domain});
      if (heard.error) {
        subtitle = heard.error;
        return;
      }
      const {text} = heard;
      if (!text) {
        subtitle = '没有听清，再试一次。';
        return;
      }
      let reply = heard.line;
      if (!reply) {
        subtitle = '阿斯拉达正在思考…';
        stage = '8B';
        reply = JSON.parse((await run(localPython, ['answer', JSON.stringify({text, history})], 100000)).stdout);
        log({event: 'head_model_reply', model: 'qwen3:8b'});
      }
      subtitle = '正在准备语音…';
      stage = '日语合成';
      await run(process.env.ASURADA_HEAD_TTS_PYTHON || voicePython, ['speak', reply.ja, output], 100000);
      const pcmReply = await loadPcm(output, signal);
      log({event: 'head_reply_pcm', bytes: pcmReply.length, ...prepareReplyPcm(pcmReply)});
      stage = '音频送达';
      captionCue.queue(reply.zh);
      await sendPcm(host, pcmReply, signal, {muted});
      // The display may miss a brief meter pulse. DONE still proves the
      // clip finished, so show the caption instead of losing it entirely.
      captionCue.complete();
      pending = heard.pending;
      if (!pending && !['cancelled', 'unlisted', 'unclear'].includes(heard.resolution)) {
        previousQuestion = text;
        history.push({role: 'user', content: text}, {role: 'assistant', content: JSON.stringify(reply)});
        if (history.length > 6) history.splice(0, history.length - 6);
      }
      log({event: 'head_answer_played', muted});
    } catch (error) {
      if (!signal.aborted) {
        // execFile errors embed argv (possibly user speech), so log the last stderr line instead.
        const detail = typeof error.stderr === 'string' ? error.stderr.trim().split('\n').at(-1) : error.message;
        log({event: 'head_voice_error', stage, error: detail || error.code || 'failed'});
        if (stage === '日语合成' || stage === '音频送达') {
          if (subtitle === '正在准备语音…') subtitle = '';
          notice = stage + '失败';
        }
        else subtitle = stage + '未完成，请再试一次。';
      }
    } finally {
      captionCue.cancel();
      if (directory) await rm(directory, {recursive: true, force: true}).catch(() => {});
      if (signal.aborted) subtitle = notice = '';
      receiving = false;
      busy = false;
    }
  }
  return {start, observePlayback: captionCue.observe, get subtitle() { return subtitle; }, get notice() { return notice; },
    get wantsMic() { return !busy || receiving; }, get busy() { return busy; }};
}
