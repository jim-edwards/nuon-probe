# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
import struct
import tempfile
import unittest
from pathlib import Path

from nuonprobe import linkrun
from nuonprobe.frames import RESULT, RUN_END, encode_frame


class LinkRunTest(unittest.TestCase):
    def test_parse_info(self):
        data = struct.pack(">6I", linkrun.MAGIC, linkrun.DONE, 0x40200100, 12, 4096, 0)
        info = linkrun.parse_info(data)
        self.assertEqual(info["log"], 0x40200100)
        self.assertEqual(info["words"], 12)
        with self.assertRaises(linkrun.LinkRunError):
            linkrun.parse_info(b"\0" * linkrun.INFO_BYTES)

    def test_parse_read(self):
        text = ("40200100  4e 50 52 4f 00 00 10 00 00 00 00 03 00 00 00 01\n"
                "40200110  de ad\n")
        self.assertEqual(linkrun.parse_read(text),
                         bytes.fromhex("4e50524f000010000000000300000001dead"))

    def test_frames_from_log(self):
        words = encode_frame(0, RESULT, [0x01000002, 0, 1500, 7]) + encode_frame(1, RUN_END, [1, 0])
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "link.bin"
            path.write_bytes(struct.pack(f">{len(words)}I", *words))
            frames = linkrun.frames_from_log(path)
        self.assertEqual([f.type for f in frames], [RESULT, RUN_END])
        self.assertEqual(frames[0].payload, [0x01000002, 0, 1500, 7])

    def test_repair_rereads_a_damaged_frame(self):
        good = encode_frame(0, RESULT, [0x01000002, 0, 1500, 7]) + encode_frame(1, RUN_END, [1, 0])
        damaged = list(good)
        damaged[5] ^= 0x05000000
        reads = []

        def read_words(at, count):
            reads.append((at, count))
            return good[at:at + count]

        self.assertEqual(linkrun.repair(damaged, read_words), len(good))
        self.assertEqual(damaged, good)
        self.assertEqual(reads, [(0, len(good))])

    def test_repair_gives_up(self):
        bad = encode_frame(0, RESULT, [1, 0, 0])
        bad[4] ^= 1
        with self.assertRaises(linkrun.LinkRunError):
            linkrun.repair(list(bad), lambda at, count: bad[at:at + count])


if __name__ == "__main__":
    unittest.main()
