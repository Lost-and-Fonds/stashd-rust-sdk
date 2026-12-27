"""Independent wire checks for the multi-method Input endpoint."""
import sys
import unittest
from pathlib import Path
from peer import LIFECYCLE, RpcPeer, frame, response
from input_peer import can_resolve, resolve_call, export_call


class Lifecycle(RpcPeer):
    def batch(self, invocation):
        call = {**LIFECYCLE, 'invocation': invocation, 'method': 'stashd:plugin/input-plugin.discover',
                'params': {'credentials': [], 'request': {'input-id': 'window', 'intent': 'refresh',
                           'options': [], 'continuation': None, 'refresh-state': None,
                           'maximum-items-per-batch': 1, 'maximum-expectation-changes-per-batch': 1}}}
        self.send(frame(call))
        callback = self.receive()
        self.assertEqual(callback['method'], 'stashd:plugin/input-host.commit-discovery-batch')
        self.assertEqual(callback['invocation'], invocation)
        self.assertEqual(callback['params'], {'batch': {'items': [], 'expectations': [],
                         'progress': {'tag': 'finished', 'value': {'tag': 'exhaustive', 'value': None}}}})
        return call, callback

    def test_http_resources_released_with_canonical_control_method(self):
        self.start()
        call = resolve_call()
        call['params']['source']['reference'] = 'https://feed.invalid/'
        self.send(frame(call))
        client = {'$resource': {'type': 'stashd:plugin/http-host.http-client', 'id': 'c'}}
        body = {'$resource': {'type': 'stashd:plugin/io-host.byte-stream', 'id': 'b'}}
        for method, result in [('http-host.open-http-client', client),
                               ('http-host.http-client.request', {'ok': {'status': 200, 'headers': [], 'body': body}}),
                               ('rpc.resource-drop', None), ('io-host.byte-stream.read', {'ok': [1, 2]}),
                               ('io-host.byte-stream.read', {'ok': None}), ('rpc.resource-drop', None)]:
            callback = self.receive()
            self.assertEqual(callback['method'], 'stashd:plugin/' + method)
            if method == 'rpc.resource-drop':
                self.assertEqual(callback['params'], {'resource': client})
                client = body
            self.send(frame(response(callback, result)))
        self.assertEqual(self.receive()['result']['ok']['id'], 'window')
        self.finish()

    def test_replayed_receipt_must_identify_requested_component(self):
        from hashlib import sha512
        key = {'asset-key': 'book', 'component-key': 'page-1'}
        call = {**LIFECYCLE, 'method': 'stashd:plugin/input-plugin.acquire', 'params': {
            'item': {'id': '1', 'reference': 'chapter', 'source': None, 'size-bytes': '3',
                     'size-estimated': False, 'metadata': []},
            'options': {'options': [], 'credentials': []},
            'request': {'intent': 'new', 'maximum-changes-per-update': 8, 'maximum-entries-per-page': 1,
                        'position': {'scope-revision': '3', 'coverage': 'complete',
                                     'capture-basis': 'edition', 'continuation': None}}}}
        for actual in [key, {**key, 'component-key': 'page-2'}]:
            self.start()
            self.send(frame(call))
            reserve = self.receive()
            self.assertEqual(reserve['method'], 'stashd:plugin/input-host.reserve')
            self.assertEqual(reserve['params'], {'key': key})
            receipt = {'id': 'receipt', 'asset-id': 'a', 'key': actual, 'size-bytes': '3',
                       'sha512': sha512(b'abc').hexdigest()}
            self.send(frame(response(reserve, {'ok': {'tag': 'already-accepted', 'value': receipt}})))
            if key == actual:
                self.assertEqual(self.receive(), response(call, {'ok': {'scope-revision': '3', 'outcome': 'complete'}}))
            else:
                self.assertIn('error', self.receive()['result'])
            self.finish()

    def test_reuse_and_ack(self):
        self.start()
        probe = can_resolve({'reference': 'window', 'values': []})
        self.send(frame(probe))
        self.assertEqual(self.receive(), response(probe, True))
        resolve = {**resolve_call(), 'invocation': 'resolve'}
        self.send(frame(resolve))
        self.assertEqual(self.receive(), response(resolve, {'ok': {'id': 'window', 'canonical-reference': None,
                         'estimated-item-count': 0, 'size-bytes': None, 'size-estimated': False, 'metadata': []}}))
        call, callback = self.batch('rejected')
        self.send(frame(response(callback, {'error': 'rejected'})))
        self.assertFalse(self.receive()['result']['error']['value']['retryable'])
        call, callback = self.batch('accepted')
        self.send(frame(response(callback, {'ok': None})))
        self.assertEqual(self.receive(), response(call, {'ok': None}))
        self.finish()

    def test_no_synthetic_reply_on_cross_invocation_ack_or_wrong_world(self):
        self.start()
        _, callback = self.batch('real')
        self.finish(True, frame({**response(callback, {'ok': None}), 'invocation': 'foreign'}))
        self.start()
        self.finish(True, frame(export_call()))


if __name__ == '__main__':
    Lifecycle.binary = Path(sys.argv.pop(1)).resolve()
    unittest.main()
