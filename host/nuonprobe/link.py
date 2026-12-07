# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
"""The host side of the probe's resident monitor.

Requests are frames (frames.py) whose type is the command and whose payload
starts with a request id. The monitor answers each with a MONITOR_REPLY
frame, [request id, reply words...], both over the link and over audio.

A transport moves words: send_words(words) and recv_words(timeout) -> words
(possibly none). The serial transport for the link adapter comes with the
adapter; tests use a loopback.
"""

import itertools
import time
from dataclasses import dataclass

from .frames import MONITOR_REPLY, FrameDecoder, encode_frame

CMD_PING = 0x40       # args echoed back
CMD_READ = 0x41       # addr, words -> words
CMD_WRITE = 0x42      # addr, words... -> count written
CMD_RUN = 0x43        # mpe, entry, end, nvalues, timeout_us, kind -> status, elapsed, values
CMD_STOP = 0x44       # mpe
CMD_STATE = 0x45      # mpe -> mpectl, excepsrc, intsrc, intctl, inten1
CMD_SET_CLOCK = 0x46  # controller bus half-period, in system clocks
CMD_JUMP = 0x47       # addr: hand over to an uploaded monitor (no reply after this one)

MAX_WORDS = 1000


class LinkError(Exception):
    pass


@dataclass
class Reply:
    request_id: int
    words: list


def encode_request(cmd, request_id, args, seq=0):
    return encode_frame(seq, cmd, [request_id] + list(args))


def decode_reply(frame):
    if frame.type != MONITOR_REPLY or not frame.payload:
        raise LinkError(f"not a monitor reply: type {frame.type:#x}")
    return Reply(frame.payload[0], frame.payload[1:])


class Link:
    def __init__(self, transport, timeout=2.0):
        self.transport = transport
        self.timeout = timeout
        self.decoder = FrameDecoder()
        self._ids = itertools.count(1)
        self._seq = itertools.count()

    def request(self, cmd, args):
        rid = next(self._ids)
        self.transport.send_words(encode_request(cmd, rid, args, next(self._seq) & 0xFFFF))
        deadline = time.monotonic() + self.timeout
        crc_errors = self.decoder.stats["crc_errors"]
        while True:
            for frame in self.decoder.feed(self.transport.recv_words(self.timeout)):
                if frame.type == MONITOR_REPLY and frame.payload and frame.payload[0] == rid:
                    return decode_reply(frame).words
            if self.decoder.stats["crc_errors"] != crc_errors:
                raise LinkError(f"corrupted reply to request {rid}")
            if time.monotonic() > deadline:
                raise LinkError(f"no reply to request {rid}")

    def ping(self, words):
        return self.request(CMD_PING, words)

    def read(self, addr, n):
        out = []
        while n > 0:
            k = min(n, MAX_WORDS)
            out += self.request(CMD_READ, [addr, k])
            addr += 4 * k
            n -= k
        return out

    def write(self, addr, words):
        for i in range(0, len(words), MAX_WORDS):
            self.request(CMD_WRITE, [addr + 4 * i] + list(words[i:i + MAX_WORDS]))

    def run(self, mpe, entry, end, nvalues=0, timeout_us=2_000_000, kind=1):
        r = self.request(CMD_RUN, [mpe, entry, end, nvalues, timeout_us, kind])
        return {"status": r[0], "elapsed_us": r[1], "values": r[2:]}

    def stop(self, mpe):
        self.request(CMD_STOP, [mpe])

    def state(self, mpe):
        names = ["mpectl", "excepsrc", "intsrc", "intctl", "inten1"]
        return dict(zip(names, self.request(CMD_STATE, [mpe])))

    def set_clock(self, half_period):
        self.request(CMD_SET_CLOCK, [half_period])

    def jump(self, addr):
        self.request(CMD_JUMP, [addr])
