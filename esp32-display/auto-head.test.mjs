import {strict as assert} from 'node:assert';
import {EventEmitter} from 'node:events';
import {test} from 'node:test';
import {broadcastTargets, defaultDevice, discoveryPort, matchesReply} from './discovery.mjs';
import {authenticateHead, sign} from './head-pairing.mjs';

test('discover on current IPv4 subnets without assuming an iPhone gateway or mask', () => {
  assert.deepEqual(broadcastTargets({
    wifi: [{address: '172.20.10.6', netmask: '255.255.255.240', family: 'IPv4', internal: false}],
    lan: [{address: '192.168.31.46', netmask: '255.255.255.0', family: 'IPv4', internal: false}],
    lo: [{address: '127.0.0.1', netmask: '255.0.0.0', family: 'IPv4', internal: true}],
    vpn: [{address: '100.100.100.10', netmask: '255.255.255.255', family: 'IPv4', internal: false}],
  }), ['172.20.10.15', '192.168.31.255']);
  const nonce = '6789abcdef012345';
  const reply = Buffer.from(`ASURADA_HEAD_V1 ${nonce} ${defaultDevice}`);
  assert.ok(matchesReply(reply, discoveryPort, nonce, defaultDevice));
  assert.ok(!matchesReply(reply, discoveryPort, nonce, '000000000000'));
  assert.ok(!matchesReply(reply, discoveryPort, 'bad-nonce', defaultDevice));
  assert.ok(!matchesReply(reply, discoveryPort + 1, nonce, defaultDevice));
});

test('pairing requires valid MAC proofs from both peers even when the response is fragmented', async () => {
  const key = Buffer.alloc(32, 134);
  const challenge = Buffer.concat([Buffer.from('CHL1'), Buffer.alloc(16, 83)]);
  class FakePeer extends EventEmitter {
    constructor(badProof) { super(); this.badProof = badProof; }
    write(data) {
      if (data === 'AUT1') {
        this.emit('data', challenge.subarray(0, 7));
        this.emit('data', challenge.subarray(7));
      } else {
        assert.deepEqual(data, sign(key, challenge));
        const tag = Buffer.from('AOK1');
        const proof = sign(key, Buffer.concat([tag, challenge]));
        if (this.badProof) proof[0] ^= 1;
        this.emit('data', Buffer.concat([tag, proof]));
      }
    }
  }
  await authenticateHead(new FakePeer(false), key);
  await assert.rejects(authenticateHead(new FakePeer(true), key), /Invalid ESP pairing proof/);
});
