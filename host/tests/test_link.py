# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
import unittest

from nuonprobe.frames import MONITOR_REPLY, FrameDecoder, encode_frame
from nuonprobe.link import (CMD_JUMP, CMD_PING, CMD_READ, CMD_RUN, CMD_SET_CLOCK, CMD_STATE,
                            CMD_STOP, CMD_WRITE, Link, LinkError, decode_reply, encode_request)


class FakeMonitor:
    """Answers requests the way probe/src/monitor.c does, over a loopback."""

    def __init__(self):
        self.memory = {}
        self.sent = []
        self.decoder = FrameDecoder()
        self.corrupt_next = False

    def send_words(self, words):
        for f in self.decoder.feed(words):
            rid, args = f.payload[0], f.payload[1:]
            if f.type == CMD_PING:
                reply = args
            elif f.type == CMD_WRITE:
                for i, w in enumerate(args[1:]):
                    self.memory[args[0] + 4 * i] = w
                reply = [len(args) - 1]
            elif f.type == CMD_READ:
                reply = [self.memory.get(args[0] + 4 * i, 0) for i in range(args[1])]
            elif f.type == CMD_RUN:
                reply = [0, 1234] + [7] * args[3]
            else:
                reply = []
            words = encode_frame(len(self.sent), MONITOR_REPLY, [rid] + reply)
            if self.corrupt_next:
                words[-1] ^= 1
                self.corrupt_next = False
            self.sent.append(words)

    def recv_words(self, timeout):
        return self.sent.pop(0) if self.sent else []


class LinkTest(unittest.TestCase):
    def test_request_round_trip(self):
        for cmd, args in ((CMD_PING, [1, 2]), (CMD_READ, [0x80000000, 4]),
                          (CMD_WRITE, [0x80001000, 5, 6]), (CMD_RUN, [1, 0x80002000, 0x80002100, 2, 1000, 1]),
                          (CMD_STOP, [1]), (CMD_STATE, [2]), (CMD_SET_CLOCK, [27]),
                          (CMD_JUMP, [0x80003000])):
            words = encode_request(cmd, 9, args)
            f = FrameDecoder().feed(words)[0]
            self.assertEqual((f.type, f.payload), (cmd, [9] + args))

    def test_decode_reply(self):
        f = FrameDecoder().feed(encode_frame(0, MONITOR_REPLY, [9, 1, 2]))[0]
        reply = decode_reply(f)
        self.assertEqual((reply.request_id, reply.words), (9, [1, 2]))

    def test_link_operations(self):
        link = Link(FakeMonitor())
        self.assertEqual(link.ping([5, 6]), [5, 6])
        link.write(0x80001000, [10, 11, 12])
        self.assertEqual(link.read(0x80001004, 2), [11, 12])
        self.assertEqual(link.run(1, 0x80002000, 0x80002100, nvalues=3),
                         {"status": 0, "elapsed_us": 1234, "values": [7, 7, 7]})

    def test_replies_matched_by_id(self):
        mon = FakeMonitor()
        link = Link(mon)
        mon.sent.append(encode_frame(99, MONITOR_REPLY, [12345, 0]))  # a stale reply
        self.assertEqual(link.ping([3]), [3])

    def test_crc_error_raises(self):
        mon = FakeMonitor()
        mon.corrupt_next = True
        with self.assertRaises(LinkError):
            Link(mon, timeout=0.01).ping([1])
