# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
import json
import tempfile
import unittest
from pathlib import Path

from nuonprobe import nuance, results
from nuonprobe.frames import FrameDecoder
from nuonprobe.pcm import words_from_wav

BUILD = nuance.ROOT / "build" / "nuance"


@unittest.skipUnless(nuance.runner_available(), "Nuance libretro runner not built")
class RunnerInNuanceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        disc = BUILD / "NUON.CD"
        if not disc.exists():
            raise unittest.SkipTest("build/nuance/NUON.CD missing: run make disc")
        with tempfile.TemporaryDirectory() as d:
            wav = nuance.run_audio(disc, 900, Path(d) / "out.wav")
            frames = FrameDecoder().feed(words_from_wav(wav))
        suite = json.loads((BUILD / "suite.json").read_text())
        cls.r = results.build(frames, suite)

    def test_results_arrive(self):
        tests = self.r["tests"]
        for name in ("constants_mpe1", "constants_self"):
            self.assertEqual(tests[name]["status"], "ok", name)
            self.assertEqual(tests[name]["values"], {"a": 0x12345678, "b": 0x9ABCDEF0}, name)
        self.assertTrue(self.r["suite_matches"])
        self.assertEqual(self.r["run_end"]["sent"], len(tests))

    def test_hang_leaves_earlier_results(self):
        tests = self.r["tests"]
        self.assertEqual(tests["hang_mpe1"]["status"], "timeout")
        self.assertEqual(tests["constants_mpe1"]["status"], "ok")
        self.assertIn("run_end", self.r)
