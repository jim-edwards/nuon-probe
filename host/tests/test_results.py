# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
import unittest

from nuonprobe import results
from nuonprobe.frames import RESULT, RUN_END, RUN_HEADER, Frame

SUITE = {"hash": 77, "tests": [
    {"full_id": 0x00000000, "name": "consts", "values": ["a", "b"], "kind": "identity"},
    {"full_id": 0x01000002, "name": "loop", "values": ["t0"], "kind": "timing"},
    {"full_id": 0x09000011, "name": "dtrom_ld_mpe1", "values": ["bytes", "crc"], "kind": "dump"},
]}


def frame(seq, type, payload):
    return Frame(seq, type, 0, payload, 0)


class BuildTest(unittest.TestCase):
    def test_build_maps_values(self):
        frames = [frame(0, RUN_HEADER, [0x10000, 5, 77, 48000]),
                  frame(1, RESULT, [0x00000000, 0, 1500, 11, 22]),
                  frame(2, RESULT, [0x01000002, 3, 2000000]),
                  frame(3, RUN_END, [2, 0])]
        r = results.build(frames, SUITE)
        self.assertEqual(r["disc_version"], 0x10000)
        self.assertEqual(r["suite_hash"], 77)
        self.assertTrue(r["suite_matches"])
        self.assertEqual(r["tests"]["consts"],
                         {"id": 0, "status": "ok", "elapsed_us": 1500,
                          "values": {"a": 11, "b": 22}, "derived": {}})
        self.assertEqual(r["tests"]["loop"]["status"], "timeout")
        self.assertEqual(r["tests"]["loop"]["values"], {})
        self.assertEqual(r["run_end"], {"sent": 2, "skipped": 0})

    def test_fault_reports_where_the_mpe_stopped(self):
        r = results.build([frame(0, RESULT, [0x01000002, 1, 2000000, 0x10, 0x20300040,
                                             0x20300050])], SUITE)
        self.assertEqual(r["tests"]["loop"]["values"],
                         {"excepsrc": 0x10, "pcexec": 0x20300040, "pcfetch": 0x20300050})
        self.assertEqual(r["tests"]["loop"]["derived"], {})

    def test_failed_dump_reports_where_the_mpe_stopped_after_its_values(self):
        r = results.build([frame(0, RESULT, [0x09000011, 1, 10000000, 256, 0xABCD, 0x40,
                                             0x20300100, 0x20300104])], SUITE)
        self.assertEqual(r["tests"]["dtrom_ld_mpe1"]["values"],
                         {"bytes": 256, "crc": 0xABCD, "excepsrc": 0x40,
                          "pcexec": 0x20300100, "pcfetch": 0x20300104})

    def test_failed_dump_from_disc_1_2_has_only_its_values(self):
        r = results.build([frame(0, RESULT, [0x09000011, 1, 10000000, 0, 0])], SUITE)
        self.assertEqual(r["tests"]["dtrom_ld_mpe1"]["values"], {"bytes": 0, "crc": 0})

    def test_unknown_id_kept(self):
        r = results.build([frame(0, RESULT, [0x09000009, 0, 7, 1])], SUITE)
        self.assertEqual(r["tests"]["unknown_09000009"]["values"], {"v0": 1})

    def test_suite_mismatch_flagged(self):
        r = results.build([frame(0, RUN_HEADER, [0x10000, 5, 78, 48000])], SUITE)
        self.assertFalse(r["suite_matches"])


class LogTest(unittest.TestCase):
    def test_log_text_unpacked(self):
        words = [0x6D6F6E69, 0x746F723A, 0x20776169, 0x74696E67]  # "monitor: waiting"
        r = results.build([frame(0, 0x12, words)], SUITE)
        self.assertEqual(r["log"], ["monitor: waiting"])
