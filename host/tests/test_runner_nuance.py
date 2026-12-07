# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
import json
import unittest

from nuonprobe import nuance

BUILD = nuance.ROOT / "build" / "nuance"


@unittest.skipUnless(nuance.runner_available(), "Nuance libretro runner not built")
class RunnerInNuanceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not (BUILD / "NUON.CD").exists():
            raise unittest.SkipTest("build/nuance/NUON.CD missing: run make disc")
        cls.r = nuance.full_run()

    def test_results_arrive(self):
        tests = self.r["tests"]
        for name in ("constants_mpe1", "constants_self"):
            self.assertEqual(tests[name]["status"], "ok", name)
            self.assertEqual(tests[name]["values"], {"a": 0x12345678, "b": 0x9ABCDEF0}, name)
        self.assertTrue(self.r["suite_matches"])
        self.assertEqual(self.r["run_end"]["sent"], len(tests))

    def test_every_test_reports(self):
        suite = json.loads((BUILD / "suite.json").read_text())
        expected_faults = {t["name"] for t in suite["tests"] if t["expect_fault"]}
        statuses = {name: t["status"] for name, t in self.r["tests"].items()}
        bad = {n: s for n, s in statuses.items()
               if s != "ok" and n != "hang_mpe1" and n not in expected_faults}
        self.assertEqual(bad, {})
        self.assertGreater(len(statuses), 300)

    def test_monitor_waits_after_the_suite(self):
        self.assertIn("monitor: waiting", self.r["log"])

    def test_hang_leaves_earlier_results(self):
        tests = self.r["tests"]
        self.assertEqual(tests["hang_mpe1"]["status"], "timeout")
        self.assertEqual(tests["constants_mpe1"]["status"], "ok")
        self.assertIn("run_end", self.r)
