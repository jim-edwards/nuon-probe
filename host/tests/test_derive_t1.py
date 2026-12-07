# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from nuonprobe.gen_timing import STAMP_VALUES, generate_t1, t1_value_names
from nuonprobe.results import NO_REPLY, derive_t1

ROOT = Path(__file__).resolve().parents[2]
SDK = Path(os.environ.get("NUON_SDK", Path.home() / "nuance-playtest" / "sdk" / "nuon-sdk"))
LLAMA = SDK / "vmlabs" / "bin" / "linux" / "llama"
HLEN, VLEN = 3432, 525


def stamp(cycles, us):
    """A stamp taken `cycles` 54 MHz cycles and `us` microseconds into a run."""
    line, h = divmod(cycles, HLEN)
    v = line % VLEN
    timer = 50000 - us  # timers count down
    return [v, h, v, 0, 40000, timer, 30000]


class DeriveT1Test(unittest.TestCase):
    def values(self, a, b, c, d):
        names = t1_value_names()
        flat = stamp(*a) + stamp(*b) + stamp(*c) + stamp(*d)
        return dict(zip(names, flat))

    def test_value_names(self):
        self.assertEqual(len(t1_value_names()), 4 * STAMP_VALUES)
        self.assertEqual(t1_value_names()[:3], ["a_vcnt", "a_hcnt", "a_vcnt2"])

    def test_one_cycle_per_tick(self):
        # 1 ms around the loop: 54,000 cycles and 1000 timer1 ticks
        d = derive_t1(self.values((1000, 0), (1100, 0), (5000, 10), (59000, 1010)), HLEN, VLEN)
        self.assertAlmostEqual(d["vdg_ticks_per_timer1_us"], 54.0, places=3)
        self.assertEqual(d["loop_vdg_ticks"], 54000)
        self.assertEqual(d["read_cost_vdg_ticks"], 100)

    def test_wrap_of_the_field(self):
        start = VLEN * HLEN - 500
        d = derive_t1(self.values((0, 0), (10, 0), (start, 0), (start + 1000, 0)), HLEN, VLEN)
        self.assertEqual(d["loop_vdg_ticks"], 1000)

    def test_no_reply_gives_none(self):
        v = self.values((0, 0), (10, 0), (20, 0), (30, 0))
        v["c_hcnt"] = NO_REPLY
        self.assertIsNone(derive_t1(v, HLEN, VLEN)["loop_vdg_ticks"])

    @unittest.skipUnless(LLAMA.exists(), "VM Labs SDK not found")
    def test_t1_source_assembles(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "t1.s"
            src.write_text(generate_t1())
            env = dict(os.environ, VMLABS=str(SDK / "vmlabs"))
            proc = subprocess.run([str(LLAMA), "-fcoff", "-nologo", "-c", "-I",
                                   str(ROOT / "probe" / "asm"), "-o", str(Path(d) / "t1.o"),
                                   str(src)], capture_output=True, text=True, env=env)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


class SuiteMatchesGeneratorTest(unittest.TestCase):
    def test_t1_toml_values_match_generator(self):
        from nuonprobe.suite import load_suite
        tests = [t for t in load_suite(ROOT / "suite").tests if t.entry == "_t_timebase"]
        self.assertTrue(tests)
        for t in tests:
            self.assertEqual(t.values, t1_value_names(), t.name)
