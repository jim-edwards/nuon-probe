# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
import random
import unittest

from nuonprobe.frames import (SYNC, FrameDecoder, channel_pattern, crc32_words,
                              encode_frame)


def decode_all(words):
    dec = FrameDecoder()
    frames = dec.feed(words)
    return frames, dec.stats


class FrameDecoderTest(unittest.TestCase):
    def test_roundtrip(self):
        frames = [encode_frame(1, 0x10, [1, 2, 3]),
                  encode_frame(2, 0x12, []),
                  encode_frame(3, 0x11, list(range(1024)), flags=5)]
        out, stats = decode_all([0] * 7 + sum(frames, []) + [0] * 3)
        self.assertEqual([(f.seq, f.type, f.flags, f.payload) for f in out],
                         [(1, 0x10, 0, [1, 2, 3]), (2, 0x12, 0, []),
                          (3, 0x11, 5, list(range(1024)))])
        self.assertEqual(out[0].offset, 7)
        self.assertEqual(stats["crc_errors"], 0)

    def test_crc_error_rejected(self):
        words = encode_frame(1, 0x10, [0x1234, 0x5678])
        words[4] ^= 1 << 9
        out, stats = decode_all(words)
        self.assertEqual(out, [])
        self.assertEqual(stats["crc_errors"], 1)

    def test_starts_mid_frame(self):
        words = encode_frame(1, 0x10, [7] * 20) + encode_frame(2, 0x10, [8] * 20)
        out, _ = decode_all(words[5:])
        self.assertEqual([f.seq for f in out], [2])

    def test_garbage_between_frames(self):
        rng = random.Random(1)
        garbage = [rng.getrandbits(32) for _ in range(2000)]
        words = encode_frame(1, 0x10, [1]) + garbage + encode_frame(2, 0x10, [2])
        out, stats = decode_all(words)
        self.assertEqual([f.payload for f in out], [[1], [2]])
        self.assertGreaterEqual(stats["resyncs"], 1)

    def test_seq_gap_counted(self):
        out, stats = decode_all(encode_frame(1, 0x10, []) + encode_frame(3, 0x10, []))
        self.assertEqual(len(out), 2)
        self.assertEqual(stats["seq_gaps"], 1)

    def test_length_over_limit_rejected(self):
        fake = [SYNC, (9 << 16) | (0x10 << 8), 5000]
        out, _ = decode_all(fake + encode_frame(4, 0x10, [42]))
        self.assertEqual([(f.seq, f.payload) for f in out], [(4, [42])])

    def test_fed_in_pieces(self):
        words = encode_frame(1, 0x10, list(range(50))) + encode_frame(2, 0x10, [9])
        dec = FrameDecoder()
        out = []
        for i in range(0, len(words), 7):
            out += dec.feed(words[i:i + 7])
        self.assertEqual([f.seq for f in out], [1, 2])

    def test_crc_matches_zlib_big_endian(self):
        self.assertEqual(crc32_words([0x31323334]), 0x9BE3E0A3)  # crc32(b"1234")

    def test_channel_pattern_known_values(self):
        p = channel_pattern()
        self.assertEqual(len(p), 512)
        self.assertEqual(p[0], 1)
        self.assertEqual(p[31], 0x80000000)
        self.assertEqual(p[32], 0xFFFFFFFE)
        self.assertEqual(p[64], 0)
        self.assertEqual(p[65], 0x01010101)
        x = 0x2545F491
        x ^= (x << 13) & 0xFFFFFFFF
        x ^= x >> 17
        x ^= (x << 5) & 0xFFFFFFFF
        self.assertEqual(p[128], x)
