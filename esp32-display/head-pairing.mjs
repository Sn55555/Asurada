import {createHmac, timingSafeEqual} from 'node:crypto';
import {readFile} from 'node:fs/promises';
import {homedir} from 'node:os';
import {join} from 'node:path';

export const pairingFile = join(homedir(), '.asurada', 'head-device.key');

export async function readPairingKey() {
  const key = await readFile(pairingFile).catch(error => {
    if (error.code === 'ENOENT') throw Error('ESP 尚未与本机配对。请用 USB 运行 head-local.sh --pair。');
    throw error;
  });
  if (key.length !== 32) throw Error('Invalid ESP pairing key');
  return key;
}

function readPacket(socket, length) {
  return new Promise((resolve, reject) => {
    let data = Buffer.alloc(0);
    const timer = setTimeout(() => finish(Error('ESP pairing response timed out')), 2300);
    function finish(error) {
      clearTimeout(timer);
      socket.off('data', receive);
      socket.off('error', finish);
      socket.off('close', closed);
      if (error) reject(error);
      else resolve(data);
    }
    function closed() { finish(Error('ESP 未通过配对验证。请确认已刷入新版，或用 USB 运行 --pair。')); }
    function receive(chunk) {
      data = Buffer.concat([data, chunk]);
      if (data.length === length) finish();
      else if (data.length > length) finish(Error('Unexpected ESP pairing response'));
    }
    socket.on('data', receive).once('error', finish).once('close', closed);
  });
}

export function sign(key, challenge) {
  return createHmac('sha256', key).update(challenge).digest();
}

export async function authenticateHead(socket, key) {
  const handshake = readPacket(socket, 20);
  socket.write('AUT1');
  const challenge = await handshake;
  if (challenge.toString('ascii', 0, 4) !== 'CHL1') throw Error('Invalid ESP pairing challenge');
  const result = readPacket(socket, 36);
  socket.write(sign(key, challenge));
  const proof = await result;
  const expected = sign(key, Buffer.concat([Buffer.from('AOK1'), challenge]));
  if (proof.toString('ascii', 0, 4) !== 'AOK1' || !timingSafeEqual(proof.subarray(4), expected)) {
    throw Error('Invalid ESP pairing proof');
  }
}
