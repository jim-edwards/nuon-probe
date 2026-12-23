# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from nuonprobe.gen_timing import (DMA_TICK_SAMPLE, MISSGAP_GAPS, MISSGAP_KINDS, TIMING_VALUES,
                                  generate_forms, generate_t4_extra, generate_t5_extra,
                                  load_forms, row_forms)
from nuonprobe.results import derive_timing

ROOT = Path(__file__).resolve().parents[2]
SDK = Path(os.environ.get("NUON_SDK", Path.home() / "nuance-playtest" / "sdk" / "nuon-sdk"))
LLAMA = SDK / "vmlabs" / "bin" / "linux" / "llama"
HLEN, VLEN = 3432, 525

SAMPLE = """
[[form]]
name = "add_rr"
packets = ["add {a},{b}"]

[[form]]
name = "add_ld"
packets = ["add {a},{b}|ld_s ({m}),{c}"]
mpes = [1]

[[form]]
name = "bra_taken"
packets = ["bra ne,{next},nop"]

[[hazard]]
name = "alu_alu"
producer = "add {a},{b}"
consumer = "add {b},{c}"
distances = [0, 2]
"""


def forms():
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "f.toml"
        p.write_text(SAMPLE)
        return load_forms(p)


def assemble(text):
    with tempfile.TemporaryDirectory() as d:
        src = Path(d) / "g.s"
        src.write_text(text)
        env = dict(os.environ, VMLABS=str(SDK / "vmlabs"))
        return subprocess.run([str(LLAMA), "-fcoff", "-nologo", "-c", "-I",
                               str(ROOT / "probe" / "asm"), "-o", str(Path(d) / "g.o"),
                               str(src)], capture_output=True, text=True, env=env)


class GenTimingTest(unittest.TestCase):
    def test_hazards_expand_by_distance(self):
        names = [f.name for f in forms()]
        self.assertEqual(names, ["add_rr", "add_ld", "bra_taken", "alu_alu_d0", "alu_alu_d2"])
        d2 = forms()[4]
        self.assertEqual(d2.packets, ["add {a},{b}", "nop", "nop", "add {b},{c}"])

    def test_one_test_per_mpe(self):
        _, tests = generate_forms(forms(), group=2)
        by_form = {}
        for t in tests:
            by_form.setdefault(t["entry"], []).append(t["mpe"])
        self.assertEqual(by_form["_t2_add_rr"], [0, 1, 2])
        self.assertEqual(by_form["_t2_add_ld"], [1])
        self.assertEqual(len({t["id"] for t in tests}), len(tests))
        self.assertEqual(tests[0]["values"], TIMING_VALUES)

    def test_overhead_variant_is_empty_loop(self):
        asm, _ = generate_forms(forms()[:1], group=2)
        body = asm.split("_t2_add_rr:")[1]
        loops = body.split("bra ne,")
        # the second counted loop holds no packets: sub straight after its label
        self.assertIn("_over", body)
        over = body.split("_over")[1].split("\n")
        self.assertEqual(over[1].strip(), "sub #1,r12")

    def test_first_stamp_is_stored_after_the_loop(self):
        # MPE 0's data cache keeps its lines over RESULTS, so a stamp stored
        # before a loop that misses would be overwritten.
        asm, _ = generate_forms(forms()[:1], group=2)
        body = asm.split("_t2_add_rr:")[1]
        before, after = body.split("_t2_add_rr_body:", 1)
        self.assertNotIn("mv_s #RESULTS+0,r1", before)
        self.assertIn("mv_s r10,r0", before)
        self.assertIn("mv_s #RESULTS+0,r1\n\tst_s r0,(r1)", after)

    @unittest.skipUnless(LLAMA.exists(), "VM Labs SDK not found")
    def test_generated_source_assembles(self):
        asm, _ = generate_forms(forms(), group=2)
        proc = assemble(asm)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    @unittest.skipUnless(LLAMA.exists(), "VM Labs SDK not found")
    def test_suite_forms_assemble(self):
        for name, group in (("t2_instructions.toml", 2), ("t3_hazards.toml", 3),
                            ("t4_memory.toml", 4), ("t5_dma.toml", 5)):
            asm, tests = generate_forms(load_forms(ROOT / "suite" / "forms" / name), group)
            proc = assemble(asm)
            self.assertEqual(proc.returncode, 0, name + "\n" + proc.stdout + proc.stderr)
            self.assertGreater(len(tests), 10, name)


def stamp(cycles, us):
    line, h = divmod(cycles, HLEN)
    v = line % VLEN
    return [v, h, v, 50000 - us]


class DeriveTimingTest(unittest.TestCase):
    def values(self, cpp, packets=1, repeat=64, loops=1024, loop_cost=3):
        body = loops * (repeat * packets * cpp + loop_cost)
        over = loops * loop_cost
        flat = stamp(1000, 0) + stamp(1000 + body, body // 54) \
            + stamp(500000, 0) + stamp(500000 + over, over // 54)
        return dict(zip(TIMING_VALUES, flat))

    def test_one_cycle(self):
        d = derive_timing(self.values(1), repeat=64, loops=1024, packets=1)
        self.assertEqual(d["cycles_per_packet"], 1.00)

    def test_three_cycles_over_two_packets(self):
        d = derive_timing(self.values(3, packets=2), repeat=64, loops=1024, packets=2)
        self.assertEqual(d["cycles_per_group"], 6.00)
        self.assertEqual(d["cycles_per_packet"], 3.00)


class HazardObserveTest(unittest.TestCase):
    def test_hazard_reports_observed_register(self):
        text = SAMPLE.replace('distances = [0, 2]', 'distances = [0, 2]\nobserve = "{c}"')
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "f.toml"
            p.write_text(text)
            asm, tests = generate_forms(load_forms(p), group=3)
        hazard = [t for t in tests if t["entry"] == "_t3_alu_alu_d2"][0]
        self.assertEqual(hazard["values"][-1], "observed")
        block = asm.split("_t3_alu_alu_d2:")[1].split("test_done")[0]
        self.assertTrue(block.rstrip().endswith("st_s r22,(r1)"))
        # never an mv_s straight after the consumer: after a load that is a
        # regfile mem-write port conflict on the N501
        self.assertIn("add r21,r22\n\tnop\n\tnop\n\tmv_s #RESULTS+", block)

    def test_observe_clears_the_word_at_m_first(self):
        # the timed loop leaves the producer's value in memory; disc 1.2's
        # store_load read it back at every distance
        text = SAMPLE.replace('distances = [0, 2]', 'distances = [0, 2]\nobserve = "{c}"')
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "f.toml"
            p.write_text(text)
            asm, _ = generate_forms(load_forms(p), group=3)
        observe = asm.split("_t3_alu_alu_d2:")[1].split("test_done")[0].split("_over:")[1]
        self.assertIn("mv_s #0,r20\n\tst_s r20,(r19)\n\tmv_s #1,r20", observe)

    def test_hazard_setup_and_after_packets(self):
        forms = {f.name: f for f in load_forms(ROOT / "suite" / "forms" / "t3_hazards.toml")}
        f = forms["addr_load_d0"]
        self.assertEqual(f.packets, ["mv_s r18,{m}", "ld_s ({m}),{b}", "nop"])
        self.assertIn("add #4,r18", f.setup)
        asm, _ = generate_forms([f], group=3)
        observe = asm.split("_over:")[1]
        self.assertIn("st_s r23,(r18)", observe)


@unittest.skipUnless(LLAMA.exists(), "VM Labs SDK not found")
class DmaTickTest(unittest.TestCase):
    def test_one_test_per_length_and_bus(self):
        _, tests = generate_t5_extra()
        names = {t["name"] for t in tests}
        for n in (1, 4, 64, 127):
            self.assertIn(f"dmatick_main_read_{n}_mpe1", names)
            self.assertIn(f"dmatick_main_write_{n}_mpe1", names)
        self.assertIn("dmatick_other_read_255_mpe1", names)
        self.assertIn("dmatick_other_write_255_mpe1", names)
        t = next(t for t in tests if t["name"] == "dmatick_main_read_4_mpe1")
        self.assertEqual(t["values"], ["active_ticks", "repeats", "window_ticks"])
        self.assertEqual(len({t["id"] for t in tests}), len(tests))

    def test_every_packet_of_the_window_samples(self):
        asm, _ = generate_t5_extra()
        block = asm.split("_t5_dmatick_main_read_4:")[1].split("_t5_dmatick_main_read_4_end")[0]
        samples = [l for l in block.splitlines() if DMA_TICK_SAMPLE in l]
        self.assertEqual(len(samples), 16)

    @unittest.skipUnless(LLAMA.exists(), "VM Labs SDK not found")
    def test_dma_tick_source_assembles(self):
        asm, _ = generate_t5_extra()
        proc = assemble('\t.include "test.i"\n\t.include "timing.i"\n\t.text\n' + asm)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


class RowFormsTest(unittest.TestCase):
    def test_lines_one_set_apart_on_both_buses(self):
        forms = {f.name: f for f in row_forms()}
        self.assertIn("rowmiss_main_2k", forms)
        self.assertIn("rowmiss_system_1024k", forms)
        f = forms["rowmiss_main_64k"]
        self.assertEqual(f.packets, ["ld_s ({m}),{b}", "add #$10000,{m}"])
        self.assertEqual((f.repeat, f.mpes, f.base), (4, (0,), 0x40400000))
        self.assertEqual(forms["rowmiss_system_64k"].base, 0x80400000)


class MissGapTest(unittest.TestCase):
    def tests(self):
        asm, tests = generate_t4_extra()
        return asm, {t["name"]: t for t in tests if t["name"].startswith("missgap_")}

    def test_one_test_per_second_access(self):
        _, tests = self.tests()
        self.assertEqual(sorted(tests), sorted(f"missgap_{k}_mpe0" for k in MISSGAP_KINDS))
        t = tests["missgap_w4_mpe0"]
        self.assertEqual((t["mpe"], t["params"]), (0, {"second": "w4"}))
        self.assertEqual(len(t["values"]), 2 * 4 * len(MISSGAP_GAPS))
        self.assertEqual(t["values"][:3], ["g0_r0", "at0_r0", "g1_r0"])

    def test_dirty_empties_the_set_with_stores(self):
        asm, _ = self.tests()
        block = lambda k: asm.split(f"_t4_missgap_{k}:")[1].split(f"_t4_missgap_{k}_end:")[0]
        self.assertIn("st_s r21,(r14)", block("dirty"))
        self.assertNotIn("st_s r21,(r14)", block("alone"))
        # no second load after the gap
        self.assertNotIn("ld_s (r20),r22", block("dirty"))
        self.assertIn("ld_s (r20),r22", block("hit"))

    def test_vidbus_and_sdrow_tests(self):
        _, tests = generate_t4_extra()
        names = {t["name"]: t for t in tests}
        self.assertEqual(names["vidbus_off_mpe0"]["values"][:2], ["vidctrl", "t0"])
        self.assertEqual(names["sdrow_stride_mpe0"]["values"][-3:], ["stride_4096", "b2b_near", "b2b_far"])
        self.assertEqual(names["sdrow_apart_mpe0"]["values"][-1], "apart_100000")

    def test_lines_stay_in_main_bus_sdram(self):
        from nuonprobe import gen_timing
        with self.assertRaises(ValueError):
            gen_timing._in_sdram(0x40800000)
        gen_timing._in_sdram(0x407FFFE0)

    @unittest.skipUnless(LLAMA.exists(), "VM Labs SDK not found")
    def test_missgap_source_assembles(self):
        asm, _ = generate_t4_extra()
        proc = assemble('\t.include "test.i"\n\t.include "timing.i"\n\t.text\n' + asm)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


class BduTest(unittest.TestCase):
    def test_bitstream(self):
        from nuonprobe.gen_timing import bdu_bitstream
        words = bdu_bitstream(1, 0x20, True)
        bits = "".join(f"{w:032b}" for w in words)
        lead = "10101010" * 64 + "0" * 23 + "1" + "00000001"
        self.assertTrue(bits.startswith(lead))
        # block 0 only: DC size 0, one coefficient (run 0, level 1), end of block
        self.assertTrue(bits[len(lead):].startswith("100" + "110" + "10" + "1"))
        self.assertEqual(len(bits) % 32, 0)

    def test_one_test_and_feed_each(self):
        from nuonprobe.gen_timing import BDU_TESTS
        asm, tests = generate_t5_extra()
        bdu = [t for t in tests if t["name"].startswith("bdu_")]
        self.assertEqual(len(bdu), len(BDU_TESTS))
        for t in bdu:
            self.assertEqual((t["mpe"], t["partner_mpe"]), (2, 1))
            self.assertIn(t["partner_entry"] + ":", asm)


class BlobSizeTest(unittest.TestCase):
    def test_every_mpe_test_fits_instruction_ram(self):
        cof = ROOT / "build" / "probe.cof"
        if not cof.exists():
            self.skipTest("build/probe.cof missing: run make disc")
        env = dict(os.environ, VMLABS=str(SDK / "vmlabs"))
        out = subprocess.run([str(SDK / "vmlabs" / "bin" / "linux" / "vmnm"), str(cof)],
                             capture_output=True, text=True, env=env, check=True).stdout
        syms = {}
        for line in out.splitlines():
            parts = line.split()
            if len(parts) == 3 and parts[1] == "T":
                syms[parts[2]] = int(parts[0], 16)
        sizes = {name: syms[name + "_end"] - addr for name, addr in syms.items()
                 if name + "_end" in syms}
        self.assertGreater(len(sizes), 50)
        # MPEs 1 and 2 have 4 KB of instruction RAM. The icache test runs
        # only on MPE 0 (8 KB) and has to stay below the cache's slot.
        from nuonprobe.gen_timing import ICACHE_SLOT
        limit = {"_t4_icache": ICACHE_SLOT}
        too_big = {n: s for n, s in sizes.items() if s > limit.get(n, 4096)}
        self.assertEqual(too_big, {})


class CommReadTest(unittest.TestCase):
    def asm(self):
        from nuonprobe.gen_timing import Asm, COMM_VDG, VID_HCNT
        a = Asm("_x")
        a.comm_read(COMM_VDG, VID_HCNT, "r10")
        return [l.strip() for l in a.lines]

    def test_drains_stale_packet_before_sending(self):
        lines = self.asm()
        send = lines.index("st_v v1,commxmit")
        self.assertIn("ld_v commrecv,v1", lines[:send])

    def test_retry_bit_set_with_target(self):
        self.assertIn(f"st_s #${65 | 1 << 13:04X},commctl", self.asm())

    def test_reply_source_checked(self):
        lines = self.asm()
        got = [i for i, l in enumerate(lines) if l.startswith("_x_got")][0]
        self.assertIn("bits #6,>>#16,r8", lines[got:])
        self.assertIn("cmp #65,r8", lines[got:])
