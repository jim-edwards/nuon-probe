# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
"""The probe's frame format and a stream decoder.

A frame is a run of 32-bit words:

    SYNC, seq << 16 | type << 8 | flags, n, payload[n], crc

The CRC is zlib's CRC-32 over the header, length and payload words,
serialised big-endian. Idle time between frames is filled with zeros.
"""

import struct
import zlib
from dataclasses import dataclass

SYNC = 0x4E50524F  # "NPRO"
MAX_PAYLOAD = 1024

CHANNEL_TEST = 0x01
RUN_HEADER = 0x02
RESULT = 0x10
DUMP_CHUNK = 0x11
LOG = 0x12
MONITOR_REPLY = 0x20
RUN_END = 0x7F

CHANNEL_SEED = 0x2545F491


def words_to_bytes(words):
    return struct.pack(f">{len(words)}I", *words)


def crc32_words(words):
    return zlib.crc32(words_to_bytes(words))


def xorshift32(x):
    x ^= (x << 13) & 0xFFFFFFFF
    x ^= x >> 17
    x ^= (x << 5) & 0xFFFFFFFF
    return x


def channel_pattern():
    """The 512 words that check whether a channel is bit-exact."""
    words = [1 << i for i in range(32)]
    words += [~(1 << i) & 0xFFFFFFFF for i in range(32)]
    words += [i * 0x01010101 & 0xFFFFFFFF for i in range(64)]
    x = CHANNEL_SEED
    for _ in range(384):
        x = xorshift32(x)
        words.append(x)
    return words


def encode_frame(seq, type, payload, flags=0):
    body = [(seq & 0xFFFF) << 16 | (type & 0xFF) << 8 | (flags & 0xFF), len(payload)]
    body += payload
    return [SYNC] + body + [crc32_words(body)]


@dataclass
class Frame:
    seq: int
    type: int
    flags: int
    payload: list
    offset: int  # word index of the sync word in the stream


class FrameDecoder:
    """Finds frames in a word stream that may start anywhere and hold noise."""

    def __init__(self):
        self._buf = []
        self._base = 0  # stream index of self._buf[0]
        self._last_seq = None
        self._in_garbage = False
        self.stats = {"crc_errors": 0, "resyncs": 0, "seq_gaps": 0}

    def feed(self, words):
        self._buf.extend(words)
        frames = []
        i = 0
        buf = self._buf
        while i < len(buf):
            w = buf[i]
            if w != SYNC:
                if w != 0 and not self._in_garbage:
                    self._in_garbage = True
                    self.stats["resyncs"] += 1
                i += 1
                continue
            if i + 3 > len(buf):
                break  # header not here yet
            n = buf[i + 2]
            if n > MAX_PAYLOAD:
                i += 1  # a sync value inside noise
                continue
            end = i + 3 + n
            if end >= len(buf):
                break  # rest of the frame not here yet
            body = buf[i + 1:end]
            if crc32_words(body) != buf[end]:
                self.stats["crc_errors"] += 1
                i += 1
                continue
            frames.append(self._frame(body, self._base + i))
            self._in_garbage = False
            i = end + 1
        del buf[:i]
        self._base += i
        return frames

    def _frame(self, body, offset):
        head = body[0]
        seq = head >> 16
        if self._last_seq is not None and seq != (self._last_seq + 1) & 0xFFFF:
            self.stats["seq_gaps"] += 1
        self._last_seq = seq
        return Frame(seq, head >> 8 & 0xFF, head & 0xFF, body[2:], offset)
