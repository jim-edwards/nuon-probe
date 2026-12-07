# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
import contextlib
import io
import json
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

from nuonprobe import cli
from nuonprobe.frames import (CHANNEL_TEST, RESULT, RUN_END, RUN_HEADER, channel_pattern,
                              encode_frame, words_to_bytes)
from nuonprobe.pcm import words_to_samples
from nuonprobe.video import PAGE_PAYLOAD_BYTES, render_page

SUITE = {"hash": 42, "tests": [{"full_id": 0x02000004, "name": "add_rr_mpe0",
                                "values": ["x", "y"], "kind": "functional"}]}


def stream():
    frames = [encode_frame(0, CHANNEL_TEST, channel_pattern()),
              encode_frame(1, RUN_HEADER, [0x10000, 77, 42, 48000]),
              encode_frame(2, RESULT, [0x02000004, 0, 100, 5, 6]),
              encode_frame(3, RUN_END, [1, 0])]
    return frames


def write_run(d):
    d = Path(d)
    words = [0] * 5000 + sum(stream(), []) + [0] * 5000
    samples = words_to_samples(words)
    (d / "spdif.raw").write_bytes(struct.pack(f"<{len(samples)}h", *samples))
    # the screen carries everything but the channel test
    data = words_to_bytes(sum(stream()[1:], []))
    pages = [render_page(data[i:i + PAGE_PAYLOAD_BYTES], n)
             for n, i in enumerate(range(0, len(data), PAGE_PAYLOAD_BYTES))]
    raw = d / "video.gray"
    raw.write_bytes(b"".join(p.pixels * 3 for p in pages))
    subprocess.run(["ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "720x480",
                    "-r", "30", "-i", str(raw), "-c:v", "ffv1", str(d / "video.mkv")], check=True)
    raw.unlink()
    suite = d / "suite.json"
    suite.write_text(json.dumps(SUITE))
    return suite


class DecodeTest(unittest.TestCase):
    def test_decode_writes_results(self):
        with tempfile.TemporaryDirectory() as d:
            suite = write_run(d)
            with contextlib.redirect_stdout(io.StringIO()):
                cli.main(["decode", d, "--suite", str(suite)])
            r = json.loads((Path(d) / "results.json").read_text())
        self.assertEqual(r["channel"], {"spdif": "exact", "video": "ok"})
        self.assertTrue(r["video_agrees"])
        self.assertEqual(r["tests"]["add_rr_mpe0"]["values"], {"x": 5, "y": 6})
        self.assertEqual(r["run_id"], Path(d).name)


class CompareTest(unittest.TestCase):
    def test_compare_lists_changed_test(self):
        a = {"tests": {"t1": {"status": "ok", "values": {"v": 1}, "derived": {"c": 1.0}},
                       "t2": {"status": "ok", "values": {"v": 2}, "derived": {}}}}
        b = {"tests": {"t1": {"status": "ok", "values": {"v": 1}, "derived": {"c": 1.0}},
                       "t2": {"status": "ok", "values": {"v": 3}, "derived": {}}}}
        self.assertEqual([d["name"] for d in cli.compare(a, b)], ["t2"])
