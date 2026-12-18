# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
import unittest

from nuonprobe import emucompare


class EmuCompareTests(unittest.TestCase):
    def test_nuance_bench_orders_values_as_the_suite(self):
        suite = {"tests": [{"name": "a", "values": ["x", "y"]}, {"name": "b", "values": ["z"]}]}
        res = {"tests": {"a": {"status": "ok", "values": {"y": 2, "x": 1}}}}
        self.assertEqual(emucompare.nuance_bench(res, suite),
                         {"a": {"status": "ok", "values": [1, 2]}})

    def test_three_way_pairs_statuses(self):
        mame = {"a": {"status": "ok", "first_diff": None},
                "b": {"status": "diff", "first_diff": "v: hw 1 mame 2"}}
        nuance = {"a": {"status": "diff", "first_diff": "v: hw 1 nuance 3"}}
        rows, counts = emucompare.three_way(mame, nuance)
        self.assertEqual(rows[0], ("a", "ok", "diff", None, "v: hw 1 nuance 3"))
        self.assertEqual(rows[1][:3], ("b", "diff", "missing"))
        self.assertEqual(counts[("ok", "diff")], 1)

    def test_report_lists_what_each_gets_wrong(self):
        rows = [("a", "ok", "diff", None, "v: hw 1 nuance 3"), ("b", "diff", "diff", "m", "n")]
        text = emucompare.report(rows, {("ok", "diff"): 1, ("diff", "diff"): 1}, "T")
        mame_part, nuance_part = text.split("## Right in MAME, not in Nuance")
        self.assertIn("`b`", mame_part.split("## Not right in MAME")[1])
        self.assertIn("`a`", nuance_part)


if __name__ == "__main__":
    unittest.main()
