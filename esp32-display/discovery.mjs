import {randomBytes} from 'node:crypto';
import {createSocket} from 'node:dgram';
import {lookup} from 'node:dns/promises';
import {isIPv4} from 'node:net';
import {networkInterfaces} from 'node:os';
import {setTimeout as wait} from 'node:timers/promises';

export const discoveryPort = 19749;
export const defaultDevice = 'a0f262e30a04';
const toInt = address => address.split('.').reduce((acc, n) => (acc << 8) | Number(n), 0) >>> 0;
const toAddress = bits => [24, 16, 8, 0].map(shift => (bits >>> shift) & 255).join('.');

export function broadcastTargets(interfaces) {
  const addresses = new Set();
  for (const entries of Object.values(interfaces)) {
    for (const {family, address, netmask, internal} of entries || []) {
      if (family !== 'IPv4' || internal || !isIPv4(address) || !isIPv4(netmask)) continue;
      const mask = toInt(netmask), hostBits = (~mask) >>> 0;
      if (!mask || hostBits < 3) continue;
      addresses.add(toAddress(toInt(address) | hostBits));
    }
  }
  return [...addresses];
}

export function matchesReply(message, port, nonce, device) {
  return port === discoveryPort && message.toString('ascii') === `ASURADA_HEAD_V1 ${nonce} ${device}`;
}

function broadcast(nonce, device, timeout, signal) {
  return new Promise((resolve, reject) => {
    const destinations = broadcastTargets(networkInterfaces());
    if (!destinations.length) { reject(Error('No Wi-Fi IPv4 address for discovery')); return; }
    const socket = createSocket('udp4');
    const probe = Buffer.from(`ASURADA_HEAD_DISCOVER_V1 ${nonce}`);
    let retry, timer, settled = false;
    function finish(error, host) {
      if (settled) return;
      settled = true;
      clearInterval(retry);
      clearTimeout(timer);
      signal.removeEventListener('abort', cancel);
      try { socket.close(); } catch {}
      if (error) reject(error);
      else resolve({host, via: 'broadcast'});
    }
    function cancel() { finish(Error('Discovery cancelled')); }
    signal.addEventListener('abort', cancel, {once: true});
    function send() {
      for (const target of destinations) socket.send(probe, discoveryPort, target, () => {});
    }
    socket.on('error', finish);
    socket.on('message', (data, peer) => {
      if (matchesReply(data, peer.port, nonce, device)) finish(null, peer.address);
    });
    timer = setTimeout(() => finish(Error('No ESP discovery reply')), timeout);
    socket.bind(0, () => {
      try {
        socket.setBroadcast(true);
        send();
        retry = setInterval(send, 650);
      } catch (error) {
        finish(error);
      }
    });
  });
}

export async function discoverHead({device = defaultDevice, timeout = 3300} = {}) {
  if (!/^[\da-f]{12}$/.test(device)) throw Error('Expected a 12-digit lowercase ESP MAC');
  const controller = new AbortController();
  let timer;
  try {
    const bonjour = wait(700, undefined, {signal: controller.signal})
      .then(() => lookup(`asurada-${device.slice(-6)}.local`, {family: 4}))
      .then(({address}) => ({host: address, via: 'bonjour'}));
    return await Promise.race([
      Promise.any([bonjour, broadcast(randomBytes(8).toString('hex'), device, timeout, controller.signal)]),
      new Promise((_, reject) => { timer = setTimeout(() => reject(Error('No ESP found on the local network')), timeout); }),
    ]);
  } finally {
    clearTimeout(timer);
    controller.abort();
  }
}
