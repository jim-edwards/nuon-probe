# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
import subprocess
import tempfile
import unittest
from pathlib import Path

from nuonprobe import nuance
from nuonprobe.frames import RUN_HEADER, FrameDecoder
from nuonprobe.video import GrayImage, decode_image, pages_to_words

DISC = nuance.ROOT / "build" / "NUON.CD"


def load_gray(png):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(png), "-f", "rawvideo",
                          "-pix_fmt", "gray", "-"], check=True, capture_output=True).stdout
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=width,height", "-of", "csv=p=0", str(png)],
                           check=True, capture_output=True, text=True).stdout
    w, h = (int(v) for v in probe.strip().split(","))
    return GrayImage(w, h, raw)


@unittest.skipUnless(nuance.cli_available(), "nuance-cli not built")
class VideoInNuanceTest(unittest.TestCase):
    def test_page_from_nuance_screenshot(self):
        self.assertTrue(DISC.exists(), "build/NUON.CD missing: run make disc")
        with tempfile.TemporaryDirectory() as d:
            png = nuance.run_shot(DISC, 300, Path(d) / "shot.png")
            page = decode_image(load_gray(png))
        self.assertIsNotNone(page, "no page decoded from the screenshot")
        frames = FrameDecoder().feed(pages_to_words([page]))
        self.assertEqual([f.type for f in frames], [RUN_HEADER])
        self.assertEqual(frames[0].payload[0], nuance.probe_version())
