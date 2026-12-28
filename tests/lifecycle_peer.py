"""Independent wire checks for the multi-method Input endpoint."""
import sys
import unittest
from pathlib import Path
from peer import LIFECYCLE, RpcPeer, frame, response
from input_peer import can_resolve, resolve_call, export_call


class Lifecycle(RpcPeer):
    def batch(self, invocation, credentials=None):
        call = {**LIFECYCLE, 'invocation': invocation, 'method': 'stashd:plugin/input-plugin.discover',
                'params': {'credentials': credentials if credentials is not None else [],
                           'request': {'input-id': 'window', 'intent': 'refresh',
                           'options': [], 'continuation': None, 'refresh-state': None,
                           'maximum-items-per-batch': 1, 'maximum-expectation-changes-per-batch': 1}}}
        self.send(frame(call))
        callback = self.receive()
        if credentials:
            return call, callback
        self.assertEqual(callback['method'], 'stashd:plugin/input-host.commit-discovery-batch')
        self.assertEqual(callback['invocation'], invocation)
        self.assertEqual(callback['params'], {'batch': {'items': [], 'expectations': [],
                         'progress': {'tag': 'finished', 'value': {'tag': 'exhaustive', 'value': None}}}})
        return call, callback

    @staticmethod
    def resource(name, label):
        return {'$resource': {'type': 'stashd:plugin/' + name, 'id': label}}

    @staticmethod
    def acquisition_call(item_id='1'):
        return {**LIFECYCLE, 'method': 'stashd:plugin/input-plugin.acquire', 'params': {
            'item': {'id': item_id, 'reference': 'chapter', 'source': None, 'size-bytes': '3',
                     'size-estimated': False, 'metadata': []},
            'options': {'options': [], 'credentials': []},
            'request': {'intent': 'new', 'maximum-changes-per-update': 8, 'maximum-entries-per-page': 1,
                        'position': {'scope-revision': '3', 'coverage': 'complete',
                                     'capture-basis': 'edition', 'continuation': None}}}}

    @staticmethod
    def activity(value):
        return {'tag': 'stdout-activity', 'value': str(value)}

    @staticmethod
    def output(channel, value):
        return {'tag': 'output', 'value': {'channel': channel, 'bytes': value}}

    @staticmethod
    def exited(code, writer):
        return {'tag': 'terminal', 'value': {'tag': 'exited',
                'value': {'code': code, 'output': writer}}}

    def begin_helper(self):
        self.start()
        call = self.acquisition_call('helper')
        self.send(frame(call))
        reservation = self.resource('input-host.acquisition-reservation', 'r')
        writer = self.resource('io-host.staged-writer', 'output-writer')
        helper = self.resource('io-host.helper-process', 'helper')
        reserve = self.receive()
        self.assertEqual(reserve['method'], 'stashd:plugin/input-host.reserve')
        self.send(frame(response(reserve, {'ok': {'tag': 'reserved', 'value': {
            'reservation': reservation, 'authorised-bytes': '3'}}})))
        opened = self.receive()
        self.assertEqual(opened['method'],
                         'stashd:plugin/input-host.acquisition-reservation.open-writer')
        self.assertEqual(opened['params']['self'], reservation)
        self.send(frame(response(opened, {'ok': writer})))
        upload = self.temporary_stream()
        started = self.receive()
        self.assertEqual(started['method'], 'stashd:plugin/io-host.start-helper')
        self.assertEqual(started['params'], {'name': 'identity', 'args': [], 'input': upload,
                                             'output': writer, 'credentials': []})
        self.send(frame(response(started, {'ok': helper})))
        return call, reservation, writer, helper

    def temporary_stream(self):
        area = self.resource('io-host.staging-area', 'area')
        temporary_writer = self.resource('io-host.staged-writer', 'temporary-writer')
        upload = self.resource('io-host.byte-stream', 'upload')
        artifact = {'reference': 'temporary', 'media-type': None, 'size-bytes': '3', 'metadata': []}
        for method, result in [('io-host.open-staging-area', area),
                               ('io-host.staging-area.create', {'ok': temporary_writer}),
                               ('io-host.staged-writer.write', {'ok': None}),
                               ('io-host.staged-writer.finish', {'ok': artifact}),
                               ('rpc.resource-drop', None),
                               ('io-host.open-staged-artifact', {'ok': upload}),
                               ('rpc.resource-drop', None)]:
            callback = self.receive()
            self.assertEqual(callback['method'], 'stashd:plugin/' + method)
            if method == 'io-host.staged-writer.write':
                self.assertEqual(bytes(callback['params']['bytes']), b'abc')
            self.send(frame(response(callback, result)))
        return upload

    def poll(self, helper, state, cancelled=False):
        callback = self.receive()
        self.assertEqual(callback['method'], 'stashd:plugin/io-host.helper-process.next-event')
        self.assertEqual(callback['params'], {'self': helper, 'wait-ms': 250})
        if isinstance(state, dict):
            state = {'tag': 'event', 'value': state}
        self.send(frame(response(callback, {'invocation-cancel-requested': cancelled,
                                             'state': state})))

    def drop(self, resource):
        callback = self.receive()
        self.assertEqual(callback['method'], 'stashd:plugin/rpc.resource-drop')
        self.assertEqual(callback['params'], {'resource': resource})
        self.send(frame(response(callback, None)))

    def test_filter_with_credentials_reports_lifecycle_errors(self):
        credentials = [{'name': 'session', 'reference': {'id': 'ref-one'}}]
        for error in ('credential-denied', 'credential-unavailable'):
            with self.subTest(error=error):
                self.start()
                call = self.acquisition_call('session')
                call['params']['options']['credentials'] = credentials
                self.send(frame(call))
                upload = self.temporary_stream()
                started = self.receive()
                self.assertEqual(started['method'], 'stashd:plugin/io-host.start-helper')
                self.assertEqual(started['params'], {
                    'name': 'tool', 'args': ['extract'], 'input': upload,
                    'output': None, 'credentials': credentials})
                self.send(frame(response(started, {'error': error})))
                reply = self.receive()
                self.assertEqual(reply['result']['error']['tag'], error)
                self.assertFalse(reply['result']['error']['value']['retryable'])
                self.assertNotIn('ref-one', repr(reply))
                self.finish()

    def test_checkpoint_helper_checkpoints_owned_writer(self):
        from hashlib import sha512
        call, reservation, writer, helper = self.begin_helper()
        self.poll(helper, self.activity(1))
        self.poll(helper, self.output('stderr', [0, 13, 255]))
        self.poll(helper, self.activity(3))
        self.poll(helper, self.exited(0, writer))
        self.poll(helper, 'end')
        self.drop(helper)
        finished = self.receive()
        self.assertEqual(finished['method'], 'stashd:plugin/io-host.staged-writer.finish')
        self.assertEqual(finished['params'], {'self': writer})
        artifact = {'reference': 'output', 'media-type': 'text/plain',
                    'size-bytes': '3', 'metadata': []}
        self.send(frame(response(finished, {'ok': artifact})))
        self.drop(writer)
        checkpoint = self.receive()
        self.assertEqual(checkpoint['method'],
                         'stashd:plugin/input-host.acquisition-reservation.checkpoint')
        self.assertEqual(checkpoint['params'], {'self': reservation, 'artifact': artifact,
                                                'continuation': 'keep'})
        receipt = {'id': 'receipt', 'asset-id': 'a',
                   'key': {'asset-key': 'book', 'component-key': 'page-1'},
                   'size-bytes': '3', 'sha512': sha512(b'abc').hexdigest()}
        self.send(frame(response(checkpoint, {'ok': receipt})))
        self.drop(reservation)
        self.assertEqual(self.receive(), response(call, {
            'ok': {'scope-revision': '3', 'outcome': 'complete'}}))
        self.finish()

    def test_checkpoint_helper_rejects_invalid_events_after_drain(self):
        scenarios = [
            ('nonmonotonic', [3, 2], None, 0, 'same'),
            ('activity-mismatch', [2], None, 0, 'same'),
            ('live-stdout', [], 'stdout', 0, 'same'),
            ('nonzero', [], None, 1, 'same'),
            ('missing-output', [], None, 0, 'missing'),
            ('wrong-writer', [3], None, 0, 'different'),
        ]
        for name, activities, channel, code, output_kind in scenarios:
            with self.subTest(name=name):
                call, _, writer, helper = self.begin_helper()
                for value in activities:
                    self.poll(helper, self.activity(value))
                if channel:
                    self.poll(helper, self.output(channel, [115, 101, 99, 114, 101, 116]))
                returned = None
                if output_kind == 'same':
                    returned = writer
                elif output_kind == 'different':
                    returned = self.resource('io-host.staged-writer', 'wrong-writer')
                self.poll(helper, self.exited(code, returned))
                self.poll(helper, 'end')
                self.drop(helper)
                if returned is not None:
                    self.drop(returned)
                reply = self.receive()
                self.assertIn('error', reply['result'])
                self.assertNotIn('secret', repr(reply))
                self.finish()

    def test_checkpoint_helper_cancels_then_drains(self):
        call, _, _, helper = self.begin_helper()
        self.poll(helper, 'pending', cancelled=True)
        cancel = self.receive()
        self.assertEqual(cancel['method'], 'stashd:plugin/io-host.helper-process.cancel')
        self.assertEqual(cancel['params'], {'self': helper})
        self.send(frame(response(cancel, None)))
        self.poll(helper, self.output('stderr', [115, 101, 99, 114, 101, 116]), cancelled=True)
        self.poll(helper, {'tag': 'terminal', 'value': 'cancelled'}, cancelled=True)
        self.poll(helper, 'end', cancelled=True)
        self.drop(helper)
        reply = self.receive()
        self.assertIn('error', reply['result'])
        self.assertNotIn('secret', repr(reply))
        self.finish()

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

    def test_discovery_get_with_credential_reads_bounded_body(self):
        self.start()
        credentials = [{'name': 'session', 'reference': {'id': 'ref-one'}}]
        call, opened = self.batch('credentialed', credentials)
        client = self.resource('http-host.http-client', 'c')
        body = self.resource('io-host.byte-stream', 'b')
        self.assertEqual(opened['method'], 'stashd:plugin/http-host.open-http-client')
        self.send(frame(response(opened, client)))
        requested = self.receive()
        self.assertEqual(requested['method'], 'stashd:plugin/http-host.http-client.request')
        self.assertEqual(requested['params']['request'], {
            'url': 'https://feed.invalid/discovery', 'method': 'GET',
            'credential': {'id': 'ref-one'}, 'headers': [], 'body': None})
        self.send(frame(response(requested, {'ok': {
            'status': 200, 'headers': [], 'body': body}})))
        self.drop(client)
        for result in ([1, 2], None):
            read = self.receive()
            self.assertEqual(read['method'], 'stashd:plugin/io-host.byte-stream.read')
            self.assertEqual(read['params'], {'self': body})
            self.send(frame(response(read, {'ok': result})))
        self.drop(body)
        commit = self.receive()
        self.assertEqual(commit['method'], 'stashd:plugin/input-host.commit-discovery-batch')
        self.send(frame(response(commit, {'ok': None})))
        self.assertEqual(self.receive(), response(call, {'ok': None}))
        self.finish()

    def test_discovery_get_classifies_http_errors_without_echoing_detail(self):
        credentials = [{'name': 'session', 'reference': {'id': 'ref-one'}}]
        for wire_error, error, retry in [
                ('denied', 'credential-denied', False),
                ('credential-unavailable', 'credential-unavailable', False),
                ('authentication-rejected', 'authentication', False),
                ({'tag': 'failed', 'value': 'private-detail'}, 'failed', False),
                ({'tag': 'body-failed', 'value': 'private-detail'}, 'unavailable', True),
                ({'tag': 'unavailable', 'value': 'private-detail'}, 'unavailable', True)]:
            with self.subTest(error=error):
                self.start()
                call, opened = self.batch('credentialed', credentials)
                client = self.resource('http-host.http-client', 'c')
                self.assertEqual(opened['method'], 'stashd:plugin/http-host.open-http-client')
                self.send(frame(response(opened, client)))
                requested = self.receive()
                self.assertEqual(requested['method'], 'stashd:plugin/http-host.http-client.request')
                self.assertEqual(requested['params']['request']['credential'], {'id': 'ref-one'})
                self.send(frame(response(requested, {'error': wire_error})))
                self.drop(client)
                reply = self.receive()
                self.assertEqual(reply['result']['error']['tag'], error)
                self.assertIs(reply['result']['error']['value']['retryable'], retry)
                self.assertNotIn('ref-one', repr(reply))
                self.assertNotIn('private-detail', repr(reply))
                self.finish()

    def test_json_post_transfers_the_staged_stream_once(self):
        self.start()
        call = resolve_call()
        url = 'https://feed.invalid/query'
        call['params']['source']['reference'] = url
        self.send(frame(call))

        def resource(name, label):
            return {'$resource': {'type': 'stashd:plugin/' + name, 'id': label}}

        area = resource('io-host.staging-area', 'a')
        writer = resource('io-host.staged-writer', 'w')
        upload = resource('io-host.byte-stream', 'u')
        client = resource('http-host.http-client', 'c')
        artifact = {'reference': 'temporary', 'media-type': None, 'size-bytes': '10', 'metadata': []}
        for method, result in [('io-host.open-staging-area', area),
                               ('io-host.staging-area.create', {'ok': writer}),
                               ('io-host.staged-writer.write', {'ok': None}),
                               ('io-host.staged-writer.finish', {'ok': artifact}),
                               ('rpc.resource-drop', None),
                               ('io-host.open-staged-artifact', {'ok': upload}),
                               ('rpc.resource-drop', None),
                               ('http-host.open-http-client', client),
                               ('http-host.http-client.request', {'error': 'denied'}),
                               ('rpc.resource-drop', None)]:
            callback = self.receive()
            self.assertEqual(callback['method'], 'stashd:plugin/' + method)
            if method == 'io-host.staged-writer.write':
                self.assertEqual(bytes(callback['params']['bytes']), b'{"page":1}')
            if method == 'http-host.http-client.request':
                self.assertEqual(callback['params']['request'], {
                    'url': url, 'method': 'POST', 'body': upload, 'credential': None,
                    'headers': [{'name': 'content-type', 'value': 'application/json'}]})
            self.send(frame(response(callback, result)))
        self.assertIn('error', self.receive()['result'])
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
