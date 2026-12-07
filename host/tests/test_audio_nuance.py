# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
import tempfile
import unittest
from pathlib import Path

from nuonprobe import nuance
from nuonprobe.frames import RUN_HEADER, FrameDecoder
from nuonprobe.pcm import check_channel, words_from_wav

COF = nuance.ROOT / "build" / "NUON.CD"  # the file that gets burned


@unittest.skipUnless(nuance.runner_available(), "Nuance libretro runner not built")
class AudioInNuanceTest(unittest.TestCase):
    def test_channel_frames_in_nuance(self):
        self.assertTrue(COF.exists(), "build/NUON.CD missing: run make disc")
        with tempfile.TemporaryDirectory() as d:
            wav = nuance.run_audio(COF, 600, Path(d) / "out.wav")
            words = words_from_wav(wav)
        report = check_channel(words)
        self.assertTrue(report.exact, report.reason)
        headers = [f for f in FrameDecoder().feed(words) if f.type == RUN_HEADER]
        self.assertTrue(headers, "no RUN_HEADER frame")
        self.assertEqual(headers[0].payload[0], nuance.probe_version())
