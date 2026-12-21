import sys
import unittest
from pathlib import Path

from peer import GUEST, LIFECYCLE, RpcPeer, encode, frame, response

METHOD = 'stashd:plugin/input-plugin.can-resolve'
REFERENCE = 'opaque:réf'  # literal é; ensure_ascii=False emits its UTF-8 bytes
MIN_I64 = str(-2**63)  # i64::MIN as a canonical signed decimal JSON string


def can_resolve(source, **fields):
    return {**LIFECYCLE, 'method': METHOD, 'params': {'source': source}, **fields}


def resolve_call():
    """Valid-shaped Input resolve frame: wrong method for the probe runner."""
    return {**LIFECYCLE, 'method': 'stashd:plugin/input-plugin.resolve',
            'params': {'source': {'reference': None, 'values': []}, 'credentials': []}}


def export_call():
    """Valid-shaped Collection Export frame: wrong method for the probe runner."""
    return {**LIFECYCLE, 'method': 'stashd:plugin/collection-export-plugin.export-collection',
            'params': {'exporter': 'demo', 'collection': {'title': None, 'entries': []},
                       'options': []}}


# The exactly configured source this Input accepts: no reference plus the
# ordered typed values enabled=true, count=i64::MIN, label="café".
CONFIGURED = {
    'reference': None,
    'values': [
        {'key': 'enabled', 'value': {'tag': 'boolean', 'value': True}},
        {'key': 'count', 'value': {'tag': 'number', 'value': MIN_I64}},
        {'key': 'label', 'value': {'tag': 'text', 'value': 'café'}},
    ],
}


class InputPeer(RpcPeer):
    def assert_probe(self, call, accepted):
        reply = self.receive()
        self.assertEqual(reply, response(call, accepted))
        # Bare boolean on the wire: assertIs rejects integers that compare equal.
        self.assertIs(reply['result'], accepted)

    def test_fresh_launch_accepts_reference(self):
        self.start()
        call = can_resolve({'reference': REFERENCE, 'values': []})
        self.send(frame(call))
        self.assert_probe(call, True)
        self.finish()

    def test_sequential_accept_decline_accept(self):
        self.start()
        first = can_resolve({'reference': REFERENCE, 'values': []},
                            id='host-1', invocation='inv-1')
        self.send(frame(first))
        self.assert_probe(first, True)
        conflict = can_resolve({'reference': REFERENCE, 'values': CONFIGURED['values']},
                               id='host-2', invocation='inv-2')
        self.send(frame(conflict, GUEST))  # exactly one GUEST-sized request
        self.assert_probe(conflict, False)
        third = can_resolve(CONFIGURED, id='host-3', invocation='inv-3')
        self.send(frame(third))
        self.assert_probe(third, True)
        empty = can_resolve({'reference': None, 'values': []},
                            id='host-4', invocation='inv-4')
        self.send(frame(empty))
        self.assert_probe(empty, False)  # structurally valid, simply unconfigured
        self.finish()

    def test_terminal_rejections_have_no_wire_reply(self):
        valid = can_resolve({'reference': REFERENCE, 'values': []})
        duplicate = frame(encode(valid).replace(
            b'"reference":"opaque:r\xc3\xa9f"',
            b'"reference":"opaque:r\xc3\xa9f","refer\\u0065nce":"opaque:r\xc3\xa9f"'))
        cases = [
            # Valid-shaped frames for wrong methods, first on the wire.
            frame(resolve_call()),
            frame(export_call()),
            # Legacy raw-string source shape.
            frame(can_resolve(REFERENCE)),
            # Credentials beside the source: not part of the probe params.
            frame({**LIFECYCLE, 'method': METHOD,
                   'params': {'source': {'reference': None, 'values': []},
                              'credentials': []}}),
            # Missing source field.
            frame({**LIFECYCLE, 'method': METHOD, 'params': {}}),
            # Wrong typed option encoding: integer where a boolean belongs.
            frame(can_resolve({'reference': None, 'values': [
                {'key': 'enabled', 'value': {'tag': 'boolean', 'value': 1}}]})),
            # Wrong typed option encoding: JSON number where a decimal string belongs.
            frame(can_resolve({'reference': None, 'values': [
                {'key': 'count', 'value': {'tag': 'number', 'value': 5}}]})),
            # Duplicate source key via encode mutation (escaped-key collision).
            duplicate,
        ]
        for bad in cases:
            with self.subTest(data=bad[:100]):
                self.start()
                # A later valid frame must never be answered: the session is dead.
                self.finish(True, bad + frame(valid))

    def test_truncated_frame_with_eof_is_terminal(self):
        self.start()
        self.finish(True, frame(can_resolve({'reference': REFERENCE,
                                             'values': []}))[:-1])


if __name__ == '__main__':
    InputPeer.binary = Path(sys.argv.pop(1)).resolve()
    unittest.main()
