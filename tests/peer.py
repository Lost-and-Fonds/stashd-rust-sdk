import json
from pathlib import Path
import struct
import subprocess
import sys
import unittest


CORPUS = json.loads(Path(__file__).with_name('vectors').joinpath('rpc-v1-vectors.json').read_bytes())
VECTORS = {item['name']: item for item in CORPUS['vectors']}
LIMITS = VECTORS['rpc-frame-size-boundaries']
GUEST = LIMITS['advertisements']['plugin']
HOST = LIMITS['advertisements']['host']
BOOT = LIMITS['bootstrap-bytes']
HELLO, ACK = VECTORS['hello-first']['frames-in-order'][:2]
LIFECYCLE, CALLBACK, _, _ = VECTORS['reentrant-correlation']['frames-in-order']


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode()


def frame(value, size=0):
    data = value if isinstance(value, bytes) else encode(value)
    if size and len(data) > size:
        raise ValueError('test payload already exceeds target')
    data = data.ljust(size)
    return struct.pack('>I', len(data)) + data


def request(exporter='demo', title=None, **fields):
    return {**LIFECYCLE, 'method': 'stashd:plugin/collection-export-plugin.export-collection',
            'params': {'exporter': exporter, 'collection': {'title': title, 'entries': []},
                       'options': []}, **fields}


def response(call, result=None):
    return {'protocol': 1, 'kind': 'response', 'id': call['id'],
            'invocation': call['invocation'], 'result': result}


def unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError('duplicate output key')
    return dict(pairs)


class RpcPeer(unittest.TestCase):
    """Shared stdlib pipe harness; each concrete module assigns `binary` in main."""

    binary: Path

    def start(self, maximum=HOST, size=0):
        self.child = subprocess.Popen([self.binary], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, env={})
        self.addCleanup(self.cleanup_child, self.child)
        hello = self.receive(BOOT)
        self.assertTrue(isinstance(hello['id'], str) and hello['id'])
        self.assertEqual(hello, {**HELLO, 'id': hello['id'],
                                'params': {**HELLO['params'], 'max-frame-bytes': GUEST}})
        self.ack = {**ACK, 'id': hello['id'], 'result': {**ACK['result'], 'max-frame-bytes': maximum}}
        if maximum is not None:
            self.send(frame(self.ack, size))

    @staticmethod
    def cleanup_child(child):
        if child.poll() is None:
            child.kill()
        child.communicate()

    def send(self, data):
        self.child.stdin.write(data)
        self.child.stdin.flush()

    def receive(self, maximum=HOST):
        header = self.child.stdout.read(4)
        self.assertEqual(len(header), 4)
        length, = struct.unpack('>I', header)
        self.assertTrue(0 < length <= maximum)
        data = self.child.stdout.read(length)
        self.assertEqual(len(data), length)
        return json.loads(data.decode(), object_pairs_hook=unique)

    def finish(self, failed=False, data=b''):
        output, diagnostics = self.child.communicate(data, timeout=4)
        self.assertEqual(output, b'')
        self.assertEqual(self.child.returncode != 0, failed, diagnostics)
        self.assertGreaterEqual(self.child.returncode, 0)
        self.assertNotIn(b'panicked', diagnostics)


class Peer(RpcPeer):
    def log(self, call, message='demo'):
        callback = self.receive()
        self.assertNotEqual(callback['id'], call['id'])
        self.assertTrue(isinstance(callback['id'], str) and callback['id'])
        self.assertEqual(callback, {**CALLBACK, 'id': callback['id'], 'invocation': call['invocation'],
                                    'method': 'stashd:plugin/logging-host.log', 'params': {'message': message}})
        return response(callback)

    def test_reuse_and_id_collision(self):
        self.start(size=BOOT)
        refused = request('unknown')
        self.send(frame(refused))
        self.assertEqual(self.receive(), response(refused, {'error': {'tag': 'unsupported',
                         'value': {'message': 'unsupported exporter', 'retryable': False}}}))
        call = request('twice', 'é', id='plugin-1', invocation='next')
        self.send(frame(call, GUEST))
        first = self.log(call, 'first')
        self.send(frame(first))
        second = self.log(call, 'second')
        self.assertNotEqual(first['id'], second['id'])
        self.send(frame(second))
        self.assertEqual(self.receive(), response(call, {'ok': {'filename': 'out',
                         'media-type': 'text/plain', 'contents': [195, 169]}}))
        self.finish()

    def test_advertisements(self):
        for case in VECTORS['rpc-frame-invalid-advertisements']['cases']:
            with self.subTest(case=case):
                self.start(None)
                if case.get('missing'):
                    del self.ack['result']['max-frame-bytes']
                else:
                    self.ack['result']['max-frame-bytes'] = case['value']
                self.finish(True, frame(self.ack))
        for maximum in [BOOT, 4294967295]:
            self.start(maximum)
            self.finish()

    def test_bad_bootstrap(self):
        for malformed in [lambda ack: frame(ack, BOOT + 1), lambda ack: frame({**ack, 'id': 'wrong'}),
                          lambda ack: frame({**ack, 'invocation': 'unexpected'}),
                          lambda ack: frame({**ack, 'protocol': 1.0}),
                          lambda ack: frame(encode(ack).replace(b'"min":1', b'"min":1,"min":1')),
                          lambda ack: frame({**ack, 'result': {**ack['result'], 'max': 2}}),
                          lambda ack: b'', lambda ack: b'\x00\x00']:
            self.start(None)
            self.ack['result']['max-frame-bytes'] = HOST
            bad = malformed(self.ack)
            with self.subTest(data=bad[:100]):
                self.finish(True, bad)

    def test_invalid_input_is_terminal(self):
        valid = encode(request())
        for bad in [frame(valid, GUEST + 1), frame(b''), frame(b'\xff'), frame(b'[]'),
                    frame(valid.replace(b'"title":null', b'"title":null,"titl\\u0065":null')),
                    frame(request(params={})), frame(request(method=LIFECYCLE['method'])),
                    frame(request(method=CALLBACK['method'])), frame(response(request())),
                    frame(request('reserved'))]:
            with self.subTest(data=bad[:100]):
                self.start()
                self.finish(True, bad + frame(request('unknown')))
        for partial in [b'\x00', frame(valid)[:-1]]:
            self.start()
            self.finish(True, partial)

    def test_callback_failure_cannot_be_ignored(self):
        for change in [None, {'id': 'wrong'}, {'invocation': 'wrong'}, {'result': {}},
                       {'error': None}, {'kind': 'request'}]:
            with self.subTest(change=change):
                self.start()
                call = request('ignore')
                self.send(frame(call))
                reply = self.log(call, 'ignored')
                self.finish(True, b'' if change is None else frame({**reply, **change}) + frame(request()))

    def test_outbound_boundary(self):
        artifact = {'filename': 'out', 'media-type': 'text/plain', 'contents': []}
        budget = HOST - len(encode(response(request(), {'ok': artifact}))) + 1
        for excess in [0, 1]:
            self.start()
            count = (budget + excess + 3) // 4
            shorter = count * 4 - budget - excess
            title = 'z' * (count - shorter) + 'A' * shorter
            artifact['contents'] = list(title.encode())
            expected = response(request(), {'ok': artifact})
            self.assertEqual(len(encode(expected)), HOST + excess)
            call = request(title=title)
            self.send(frame(call))
            self.send(frame(self.log(call)))
            if not excess:
                self.assertEqual(self.receive(), expected)
            self.finish(bool(excess))


if __name__ == '__main__':
    Peer.binary = Path(sys.argv.pop(1)).resolve()
    unittest.main()
