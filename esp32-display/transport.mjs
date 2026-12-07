import {deflateRawSync} from 'node:zlib';

const headerBytes = 24;
const deflateFlag = 0x80000000;

export function compressFrame(packet) {
  if (packet.length < headerBytes + 512 || packet.toString('ascii', 0, 4) !== 'ASU2') return packet;
  const payload = deflateRawSync(packet.subarray(headerBytes), {level: 6});
  if (payload.length >= packet.length - headerBytes) return packet;
  const header = Buffer.from(packet.subarray(0, headerBytes));
  header.writeUInt32LE(payload.length, 8);
  header.writeUInt32LE((header.readUInt32LE(16) | deflateFlag) >>> 0, 16);
  return Buffer.concat([header, payload]);
}
