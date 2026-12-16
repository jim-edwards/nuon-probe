# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
import json
import zlib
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

    def test_bench_tests_carry_the_partner(self):
        suite = json.loads(SUITE.read_text())
        syms = mamebench.elf_symbols(ELF)
        t = mamebench.bench_tests(ELF, suite, only="^roundtrip_12_mpe1$")[0]
        self.assertEqual(t["partner"]["mpe"], 2)
        self.assertEqual(len(t["partner"]["code"]), syms["_t6_echo_end"] - syms["_t6_echo"])

    def test_bench_tests_leave_out_the_probes_own_mpe(self):
        suite = json.loads(SUITE.read_text())
        tests = mamebench.bench_tests(ELF, suite)
        self.assertTrue(tests)
        self.assertTrue(all(t["mpe"] in (0, 1, 2) for t in tests))


MAME = Path.home() / "sand" / "mame" / "n501"
ROMS = Path.home() / "sand" / "nuon" / "roms"
DONE = "8a227a72dc05" "8900807fdc3c" "cc20" "f001" "8100" "8100"


@unittest.skipUnless(MAME.exists() and ROMS.exists(), "MAME n501 build not found")
class MameTest(unittest.TestCase):
    def run_tests(self, tests):
        with tempfile.TemporaryDirectory() as d:
            data = Path(d) / "data.lua"
            mamebench.write_lua_data(tests, data, mamebench.dump_params({}))
            return mamebench.parse_output(mamebench.run_mame(MAME, ROMS, data, Path(d) / "out.txt"))

    def test_a_stopped_mpe_leaves_no_load_in_flight(self):
        # mv_s #$20100000,r1 ; ld_s (r1),r2 ; then a word that is no
        # instruction, which stops the MPE with the load still on its way
        stops = {"name": "stops", "mpe": 1, "code": bytes.fromhex("890080" "00dc20" "c822" "a000"),
                 "nvalues": 0, "timeout_ms": 5}
        done = {"name": "done", "mpe": 1, "code": bytes.fromhex(DONE), "nvalues": 0, "timeout_ms": 5}
        got = self.run_tests([stops, done])
        self.assertEqual(got["stops"]["status"], "timeout")
        self.assertEqual(got["done"]["status"], "ok")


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

    def test_parse_output_with_a_dump(self):
        # the probe's CRC: CRC-32 of the words as big-endian bytes
        got = mamebench.parse_output(["dump d 0102030405060708", "bench d ok 8"])
        self.assertEqual(got["d"], {"status": "ok", "values": [8, zlib.crc32(bytes(range(1, 9)))]})

    def test_write_lua_data(self):
        tests = [{"name": "x", "mpe": 1, "entry": 0x80000000, "code": b"\x01\x02\xab",
                  "nvalues": 2, "timeout_ms": 5, "kind": "functional",
                  "pre": [(0x20500FF8, 0x211)], "partner": {"mpe": 2, "code": b"\x81\x00"}}]
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "data.lua"
            mamebench.write_lua_data(tests, path, [0x40550000, 0x200000, 0x40400000, 0])
            text = path.read_text()
        self.assertIn("params = { 0x40550000, 0x200000, 0x40400000, 0x0 }", text)
        self.assertIn('name = "x"', text)
        self.assertIn('code = "0102ab"', text)
        self.assertIn("nvalues = 2", text)
        self.assertIn("timeout_ms = 5", text)
        self.assertIn('kind = "functional"', text)
        self.assertIn("pre = { { 0x20500FF8, 0x211 } }", text)
        self.assertIn('partner = { mpe = 2, code = "8100" }', text)


class CompareTest(unittest.TestCase):
    SUITE = {"tests": [{"name": "a", "values": ["zeta", "alpha"]},
                       {"name": "f", "values": ["x"]}]}

    def test_dump_params_follow_the_hardware_run(self):
        hw = {"tests": {"window_dtram_1000_mpe0": {"status": "ok", "values": {"own": 0x40550000, "far": 1}}}}
        self.assertEqual(mamebench.dump_params(hw)[0], 0x40550000)
        self.assertEqual(mamebench.dump_params({"tests": {}})[0], 0x40200000)

    def test_dump_params_take_the_pixel_buffer(self):
        hw = {"tests": {"pixmap_t4_16x16": {"status": "ok", "values": {"base": 0x40750000, "p0": 1}}}}
        self.assertEqual(mamebench.dump_params(hw)[2], 0x40750000)

    def test_start_state_from_the_hardware_run(self):
        # a cache test starts from the tags and pointer the player had
        hw = {"tests": {"t": {"status": "ok", "values": {"start_s1w2": 0x40001001,
                                                         "start_dcachectl": 0x2211, "x": 5}}}}
        self.assertEqual(mamebench.start_state(hw["tests"]["t"]),
                         [(0x20400204, 0x40001001), (0x20500FF8, 0x2211)])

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

    def test_compare_skips_state_left_by_the_previous_test(self):
        # ld_p leaves a vector's fourth element as the test before left it
        suite = {"tests": [{"name": "t", "values": ["r", "cc_at_start", "start_s0w0", "ld_p3_3",
                                                    "iram_before", "dcachectl"]}]}
        hw = {"tests": {"t": {"status": "ok", "values": {"r": 5, "cc_at_start": 1, "start_s0w0": 7,
                                                         "ld_p3_3": 9, "iram_before": 3,
                                                         "dcachectl": 0x2211}}}}
        got = mamebench.compare({"t": {"status": "ok", "values": [5, 0, 0, 0, 0, 0x1211]}}, hw, suite)["t"]
        self.assertEqual((got["status"], got["matched"], got["total"]), ("ok", 1, 1))

    def test_compare_leaves_timing_values_out(self):
        suite = {"tests": [{"name": "t", "values": ["body_a_vcnt", "seen", "over_b_hcnt"]},
                           {"name": "u", "values": ["body_a_vcnt", "body_a_timer1"]}]}
        hw = {"tests": {"t": {"status": "ok", "values": {"body_a_vcnt": 9, "seen": 2, "over_b_hcnt": 3}},
                        "u": {"status": "ok", "values": {"body_a_vcnt": 9, "body_a_timer1": 0}}}}
        bench = {"t": {"status": "ok", "values": [0, 2, 0]}, "u": {"status": "ok", "values": [0, 0]}}
        got = mamebench.compare(bench, hw, suite)
        self.assertEqual((got["t"]["status"], got["t"]["matched"], got["t"]["total"]), ("ok", 1, 1))
        self.assertEqual(got["u"]["status"], "timing")

    TIMED = {"name": "tm", "kind": "timing", "entry": "_tm",
             "params": {"repeat": 1, "loops": 100, "packets": 1},
             "values": [f"{s}_{f}" for s in ("body_a", "body_b", "over_a", "over_b")
                        for f in ("vcnt", "hcnt", "vcnt2", "timer1")]}

    @staticmethod
    def stamps(body, over):
        """Stamps on one video line: the body loop takes body ticks, the
        empty loop over."""
        v = {}
        for s, h in (("body_a", 100), ("body_b", 100 + body), ("over_a", 1000),
                     ("over_b", 1000 + over)):
            v.update({f"{s}_vcnt": 7, f"{s}_hcnt": h, f"{s}_vcnt2": 7, f"{s}_timer1": 0})
        return v

    def test_compare_timing_by_derived_figures(self):
        suite = {"tests": [self.TIMED]}
        hw = {"tests": {"tm": {"status": "ok", "values": self.stamps(500, 400),
                               "derived": {"cycles_per_group": 1.0, "cycles_per_packet": 1.0}}}}
        names = self.TIMED["values"]
        close = self.stamps(501, 400)
        got = mamebench.compare({"tm": {"status": "ok", "values": [close[n] for n in names]}}, hw, suite)
        self.assertEqual(got["tm"]["status"], "ok")
        far = self.stamps(767, 400)
        got = mamebench.compare({"tm": {"status": "ok", "values": [far[n] for n in names]}}, hw, suite)
        self.assertEqual(got["tm"]["status"], "diff")
        self.assertTrue(got["tm"]["first_diff"].startswith("cycles_per_group: hw 1.0 mame 3.67"))

    def test_compare_dma_timing_within_the_players_spread(self):
        # the player's DMA times vary by up to 12% between runs
        spec = dict(self.TIMED, group=5)
        suite = {"tests": [spec]}
        hw = {"tests": {"tm": {"status": "ok", "values": self.stamps(500, 400),
                               "derived": {"cycles_per_group": 1.0, "cycles_per_packet": 1.0}}}}
        names = spec["values"]
        near = self.stamps(510, 400)
        got = mamebench.compare({"tm": {"status": "ok", "values": [near[n] for n in names]}}, hw, suite)
        self.assertEqual(got["tm"]["status"], "ok")
        far = self.stamps(520, 400)
        got = mamebench.compare({"tm": {"status": "ok", "values": [far[n] for n in names]}}, hw, suite)
        self.assertEqual(got["tm"]["status"], "diff")

    def test_compare_dma_ticks_per_transfer(self):
        spec = {"name": "dt", "kind": "functional", "group": 5, "entry": "_dt",
                "values": ["active_ticks", "repeats", "window_ticks"]}
        suite = {"tests": [spec]}
        hw = {"tests": {"dt": {"status": "ok", "derived": {},
                               "values": {"active_ticks": 800, "repeats": 8, "window_ticks": 304}}}}
        got = mamebench.compare({"dt": {"status": "ok", "values": [850, 8, 304]}}, hw, suite)
        self.assertEqual(got["dt"], {"status": "ok", "matched": 3, "total": 3, "first_diff": None})
        got = mamebench.compare({"dt": {"status": "ok", "values": [1000, 8, 304]}}, hw, suite)
        self.assertEqual(got["dt"]["first_diff"], "ticks_per_transfer: hw 100.0 mame 125.0")

    def test_compare_timing_without_stamps(self):
        suite = {"tests": [self.TIMED]}
        hw = {"tests": {"tm": {"status": "ok", "values": self.stamps(500, 400),
                               "derived": {"cycles_per_group": 1.0, "cycles_per_packet": 1.0}}}}
        bench = {"tm": {"status": "ok", "values": [0xFFFFFFFF] * 16}}
        self.assertEqual(mamebench.compare(bench, hw, suite)["tm"]["status"], "timing")

    def test_compare_the_time_base_by_its_figures(self):
        names = [f"{s}_{f}" for s in "abcd" for f in ("vcnt", "hcnt", "vcnt2", "timerpre",
                                                       "timer0", "timer1", "timer2")]
        spec = {"name": "tb", "kind": "timing", "entry": "_t_timebase", "values": names}

        def stamps(read, loop):
            v = {n: 0 for n in names}
            v.update({"a_hcnt": 0, "b_hcnt": read, "c_hcnt": 0, "d_vcnt": loop // 3432,
                      "d_vcnt2": loop // 3432, "d_hcnt": loop % 3432})
            return [v[n] for n in names]
        hw = {"tests": {"tb": {"status": "ok", "values": dict(zip(names, stamps(329, 40329))),
                               "derived": {"read_cost_vdg_ticks": 329, "loop_vdg_ticks": 40329,
                                           "loop_timer1_ticks": 0, "vdg_ticks_per_timer1_us": None}}}}
        suite = {"tests": [spec]}
        got = mamebench.compare({"tb": {"status": "ok", "values": stamps(330, 40330)}}, hw, suite)
        self.assertEqual(got["tb"]["status"], "ok")
        got = mamebench.compare({"tb": {"status": "ok", "values": stamps(273, 40272)}}, hw, suite)
        self.assertEqual(got["tb"]["first_diff"], "read_cost_vdg_ticks: hw 329 mame 273")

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
