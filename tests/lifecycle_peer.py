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
