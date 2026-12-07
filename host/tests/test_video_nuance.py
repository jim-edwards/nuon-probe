# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
import subprocess
import tempfile
import unittest
from pathlib import Path

from nuonprobe import nuance
from nuonprobe.frames import RESULT, RUN_END, RUN_HEADER, FrameDecoder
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
    def test_pages_from_nuance_screenshots(self):
        self.assertTrue(DISC.exists(), "build/NUON.CD missing: run make disc")
        with tempfile.TemporaryDirectory() as d:
            pngs = nuance.run_shots(DISC, 600, 5, d)
            pages = {}
            for png in pngs:
                page = decode_image(load_gray(png))
                if page is not None:
                    pages[page.page_seq] = page
        self.assertTrue(pages, "no page decoded from the screenshots")
        self.assertEqual(sorted(pages), list(range(len(pages))), "a page was missed")
        frames = FrameDecoder().feed(pages_to_words(pages.values()))
        types = [f.type for f in frames]
        self.assertEqual(types[0], RUN_HEADER)
        self.assertEqual(frames[0].payload[0], nuance.probe_version())
        self.assertIn(RESULT, types)
        self.assertEqual(types[-1], RUN_END)
