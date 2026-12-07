# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "build"
NUANCE = Path(os.environ.get("NUANCE_DIR", Path.home() / "NuanceResurrection"))
NUANCE_CLI = NUANCE / "build-testing" / "nuance-cli"
NUON_CD_LIMIT = 4_718_592


def gray_pixels(png: Path) -> bytes:
    """Decode an image to 8-bit gray with ffmpeg."""
    return subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(png), "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        check=True, capture_output=True).stdout


class BuildTest(unittest.TestCase):
    def test_nuon_cd_exists_and_fits(self):
        cd = BUILD / "NUON.CD"
        self.assertTrue(cd.exists(), "build/NUON.CD missing: run make disc")
        self.assertLessEqual(cd.stat().st_size, NUON_CD_LIMIT)

    @unittest.skipUnless(NUANCE_CLI.exists(), f"{NUANCE_CLI} not built")
    def test_cof_runs_in_nuance(self):
        cof = BUILD / "probe.cof"
        self.assertTrue(cof.exists(), "build/probe.cof missing: run make disc")
        with tempfile.TemporaryDirectory() as out:
            subprocess.run([str(NUANCE_CLI), "--frames", "120", "--shot-every", "120",
                            "--out", out, "--timeout", "60", str(cof)],
                           check=True, capture_output=True)
            pixels = gray_pixels(Path(out) / "frame_000120.png")
        self.assertGreater(max(pixels) - min(pixels), 64, "screen is a flat colour")
