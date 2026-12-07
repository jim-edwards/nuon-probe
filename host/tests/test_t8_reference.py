# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
"""The host can regenerate T8's operands and checksums, so MAME can too.

Checked against Nuance's add, which Nuance gets right.
"""
import unittest

from nuonprobe import nuance
from nuonprobe.gen_timing import T8_OPS, T8_SETS, t8_checksum, t8_operands

BUILD = nuance.ROOT / "build" / "nuance"


@unittest.skipUnless(nuance.runner_available(), "Nuance libretro runner not built")
class T8ReferenceInNuanceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not (BUILD / "NUON.CD").exists():
            raise unittest.SkipTest("build/nuance/NUON.CD missing: run make disc")
        cls.r = nuance.full_run()

    def test_add_results_match_host_operands(self):
        op = [i for i, (name, _, _) in enumerate(T8_OPS) if name == "add"][0]
        t = self.r["tests"]["t8_add"]
        self.assertEqual(t["status"], "ok")
        expected = [(a + b) & 0xFFFFFFFF for a, b in t8_operands(op)]
        got = [t["values"][f"result{i}"] for i in range(T8_SETS)]
        self.assertEqual(got, expected)
        self.assertEqual(t["values"]["hash_results"], t8_checksum(expected))
        flags = [t["values"][f"flags{i}"] for i in range(T8_SETS)]
        self.assertEqual(t["values"]["hash_flags"], t8_checksum(flags))
