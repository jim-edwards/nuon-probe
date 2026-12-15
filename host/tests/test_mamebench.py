# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
import json
import tempfile
import unittest
from pathlib import Path

from nuonprobe import mamebench

ROOT = Path(__file__).resolve().parents[2]
ELF = ROOT / "build" / "link" / "probe.elf"
SUITE = ROOT / "build" / "link" / "suite.json"


@unittest.skipUnless(ELF.exists() and SUITE.exists(), "link build not found")
class ElfTest(unittest.TestCase):
    def test_elf_symbols_find_a_test_block(self):
        syms = mamebench.elf_symbols(ELF)
        self.assertIn("_t8_add", syms)
        self.assertGreater(syms["_t8_add_end"], syms["_t8_add"])

    def test_bench_tests_take_blocks_by_entry(self):
        suite = json.loads(SUITE.read_text())
        syms = mamebench.elf_symbols(ELF)
        tests = mamebench.bench_tests(ELF, suite, only="^t8_add$")
        self.assertEqual([t["name"] for t in tests], ["t8_add"])
        t = tests[0]
        self.assertEqual(len(t["code"]), syms["_t8_add_end"] - syms["_t8_add"])
        spec = next(s for s in suite["tests"] if s["name"] == "t8_add")
        self.assertEqual(t["nvalues"], len(spec["values"]))
        self.assertEqual(t["mpe"], spec["mpe"])

    def test_bench_tests_leave_out_the_probes_own_mpe(self):
        suite = json.loads(SUITE.read_text())
        tests = mamebench.bench_tests(ELF, suite)
        self.assertTrue(tests)
        self.assertTrue(all(t["mpe"] in (0, 1, 2) for t in tests))


class OutputTest(unittest.TestCase):
    def test_parse_output(self):
        got = mamebench.parse_output([
            "some MAME chatter",
            "bench t8_add ok 1 a",
            "bench load_mv_d0_mpe1 fault 10 20300014",
            "bench t8_sub timeout",
        ])
        self.assertEqual(got["t8_add"], {"status": "ok", "values": [1, 10]})
        self.assertEqual(got["load_mv_d0_mpe1"], {"status": "fault", "values": [0x10, 0x20300014]})
        self.assertEqual(got["t8_sub"], {"status": "timeout", "values": []})

    def test_write_lua_data(self):
        tests = [{"name": "x", "mpe": 1, "entry": 0x80000000, "code": b"\x01\x02\xab",
                  "nvalues": 2, "timeout_ms": 5}]
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "data.lua"
            mamebench.write_lua_data(tests, path)
            text = path.read_text()
        self.assertIn('name = "x"', text)
        self.assertIn('code = "0102ab"', text)
        self.assertIn("nvalues = 2", text)
        self.assertIn("timeout_ms = 5", text)


class CompareTest(unittest.TestCase):
    SUITE = {"tests": [{"name": "a", "values": ["zeta", "alpha"]},
                       {"name": "f", "values": ["x"]}]}

    def test_compare_reads_values_by_name(self):
        # results.json is saved with sorted keys: alpha before zeta
        hw = {"tests": {"a": {"status": "ok", "values": {"alpha": 2, "zeta": 1}}}}
        bench = {"a": {"status": "ok", "values": [1, 2]}}
        got = mamebench.compare(bench, hw, self.SUITE)
        self.assertEqual(got["a"], {"status": "ok", "matched": 2, "total": 2, "first_diff": None})

    def test_compare_names_the_first_difference(self):
        hw = {"tests": {"a": {"status": "ok", "values": {"alpha": 3, "zeta": 1}}}}
        bench = {"a": {"status": "ok", "values": [1, 2]}}
        got = mamebench.compare(bench, hw, self.SUITE)["a"]
        self.assertEqual((got["matched"], got["first_diff"]), (1, "alpha: hw 3 mame 2"))

    def test_compare_faults_by_excepsrc_and_pc(self):
        hw = {"tests": {"f": {"status": "fault",
                              "values": {"excepsrc": 16, "pcexec": 0x2030006C, "pcfetch": 0x20300072}}}}
        same = mamebench.compare({"f": {"status": "fault", "values": [16, 0x2030006C]}}, hw, self.SUITE)
        self.assertEqual(same["f"]["status"], "ok")
        other = mamebench.compare({"f": {"status": "timeout", "values": []}}, hw, self.SUITE)
        self.assertEqual(other["f"]["status"], "status")
        self.assertEqual(other["f"]["first_diff"], "status: hw fault mame timeout")


if __name__ == "__main__":
    unittest.main()
