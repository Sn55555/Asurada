import {strict as assert} from 'node:assert';
import {Readable} from 'node:stream';
import {test} from 'node:test';
import {createSubtitleCue, makeWav, prepareReplyPcm, readMic} from './head-voice.mjs';

const magic = Buffer.from('MI16');
const blockLength = Buffer.from([128, 2]);
const terminator = Buffer.alloc(2);

test('microphone frames survive arbitrary TCP fragmentation', async () => {
  const sample = Buffer.alloc(640, 23);
  const wire = Buffer.concat([magic, blockLength, sample, blockLength, sample, terminator]);
  const chunks = [];
  for (let i = 0; i < wire.length; i += 7) chunks.push(wire.subarray(i, i + 7));
  assert.deepEqual(await readMic(Readable.from(chunks)), Buffer.concat([sample, sample]));
});

test('truncated or malformed microphone records are not sent to ASR', async () => {
  await assert.rejects(readMic(Readable.from([magic, blockLength, Buffer.alloc(10)])), /disconnected/);
  await assert.rejects(readMic(Readable.from([Buffer.from('AU16')])), /header/);
  await assert.rejects(readMic(Readable.from([magic, Buffer.from([255, 255])])), /length/);
  await assert.rejects(readMic(Readable.from([Buffer.concat([magic, terminator, terminator])])), /trailer/);
});

test('ASR WAV encodes little-endian mono 16 kHz PCM', () => {
  const pcm = Buffer.from([0xab, 0x0b, 0xde, 0xfd]);
  const wav = makeWav(pcm);
  assert.equal(wav.toString('ascii', 0, 4), 'RIFF');
  assert.equal(wav.readUInt32LE(4), wav.length - 8);
  assert.equal(wav.readUInt16LE(20), 1);
  assert.equal(wav.readUInt16LE(22), 1);
  assert.equal(wav.readUInt32LE(24), 16000);
  assert.equal(wav.readUInt16LE(34), 16);
  assert.equal(wav.readUInt32LE(40), pcm.length);
  assert.deepEqual(wav.subarray(44), pcm);
});

test('quiet replies get bounded gain without changing loud or silent clips', () => {
  const quiet = Buffer.alloc(4);
  quiet.writeInt16LE(1000);
  quiet.writeInt16LE(-2000, 2);
  const level = prepareReplyPcm(quiet);
  assert.equal(level.gainDb, 12);
  assert.equal(level.peak, -quiet.readInt16LE(2));
  const mid = Buffer.alloc(2);
  mid.writeInt16LE(9000);
  assert.ok(prepareReplyPcm(mid).peak <= Math.ceil(32767 * .55));
  const loud = Buffer.alloc(2);
  loud.writeInt16LE(-32768);
  assert.equal(prepareReplyPcm(loud).gainDb, 0);
  assert.equal(loud.readInt16LE(), -32768);
  assert.throws(() => prepareReplyPcm(Buffer.alloc(640)), /no usable audio/);
});

test('Chinese subtitles wait for ESP playback with signal, and are shown only once', () => {
  const shown = [];
  const cue = createSubtitleCue((...args) => shown.push(args));
  cue.observe({active: true, levels: [0.1]});
  cue.queue('我在听。');
  cue.observe({active: false, levels: [0.3]});
  cue.observe({active: true, levels: [0, 0]});
  assert.deepEqual(shown, []);
  cue.observe({active: true, levels: [0.1]});
  cue.observe({active: true, levels: [0.2]});
  cue.complete();
  assert.deepEqual(shown, [['我在听。', 'device_voice']]);
});

test('a missed playback pulse only releases the subtitle on successful completion', () => {
  const shown = [];
  const cue = createSubtitleCue((...args) => shown.push(args));
  cue.queue('播报失败的字幕');
  cue.cancel();
  cue.observe({active: true, levels: [0.2]});
  assert.deepEqual(shown, []);
  cue.queue('可以了。');
  cue.complete();
  assert.deepEqual(shown, [['可以了。', 'device_done']]);
});
