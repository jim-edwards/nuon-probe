# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from nuonprobe.gen_timing import (T8_EDGES, T8_SETS, generate_t6, generate_t7, generate_t8,
                                  t8_checksum, t8_operands)
from nuonprobe.suite import generate_table, load_suite

ROOT = Path(__file__).resolve().parents[2]
SDK = Path(os.environ.get("NUON_SDK", Path.home() / "nuance-playtest" / "sdk" / "nuon-sdk"))
LLAMA = SDK / "vmlabs" / "bin" / "linux" / "llama"


def assemble(text):
    with tempfile.TemporaryDirectory() as d:
        src = Path(d) / "g.s"
        src.write_text(text)
        env = dict(os.environ, VMLABS=str(SDK / "vmlabs"))
        return subprocess.run([str(LLAMA), "-fcoff", "-nologo", "-c", "-I",
                               str(ROOT / "probe" / "asm"), "-o", str(Path(d) / "g.o"),
                               str(src)], capture_output=True, text=True, env=env)


class GenerateTest(unittest.TestCase):
    def test_t6_round_trips_have_partners(self):
        _, tests = generate_t6()
        trips = [t for t in tests if t["name"].startswith("roundtrip_")]
        self.assertEqual(len([t for t in trips if "irq" not in t["name"]]), 6)
        for t in trips:
            self.assertNotEqual(t["mpe"], t["partner_mpe"])
            self.assertIn(t["partner_entry"], ("_t6_echo", "_t6_echo_irq"))
        full = [t for t in tests if t["name"] == "full_receiver_mpe1"][0]
        self.assertEqual(full["partner_entry"], "_t6_idle")

    def test_t7_disables_interrupts_before_done(self):
        asm, _ = generate_t7()
        block = asm.split("_t7_swint:")[1].split("test_done")[0]
        self.assertIn("st_s #0,inten1", block)

    def test_t8_sets_cc_before_every_operation(self):
        # disc 1.0 let flags carry from one set to the next and from the
        # test before; each set now starts from a known cc
        asm, tests = generate_t8()
        add = asm.split("_t8_add:")[1].split("test_done")[0]
        self.assertEqual(add.count("st_s #0,cc"), add.count("add r20,r21"))
        cz = asm.split("_t8_addwc_cz:")[1].split("test_done")[0]
        self.assertIn("st_s #3,cc\n\tnop\n\tnop\n\taddwc r20,r21", cz)
        self.assertEqual(tests[0]["values"][-1], "cc_at_start")

    @unittest.skipUnless(LLAMA.exists(), "VM Labs SDK not found")
    def test_generated_sources_assemble(self):
        for gen in (generate_t6, generate_t7, generate_t8):
            asm, _ = gen()
            proc = assemble(asm)
            self.assertEqual(proc.returncode, 0, gen.__name__ + proc.stdout + proc.stderr)


class T8ReferenceTest(unittest.TestCase):
    def test_operands_start_with_edges(self):
        ops = t8_operands(0)
        self.assertEqual(len(ops), T8_SETS)
        self.assertEqual(ops[:len(T8_EDGES)], T8_EDGES)

    def test_operands_follow_xorshift_from_seed(self):
        x = 0xC0FFEE00 + 3
        steps = []
        for _ in range(2):
            x ^= (x << 13) & 0xFFFFFFFF
            x ^= x >> 17
            x ^= (x << 5) & 0xFFFFFFFF
            steps.append(x)
        self.assertEqual(t8_operands(3)[len(T8_EDGES)], tuple(steps))

    def test_checksum_is_times_33_xor(self):
        self.assertEqual(t8_checksum([1, 2]), ((1 * 33) & 0xFFFFFFFF) ^ 2)


class PartnerTableTest(unittest.TestCase):
    @unittest.skipUnless(LLAMA.exists(), "VM Labs SDK not found")
    def test_table_has_partner_words(self):
        toml = """
[[test]]
id = 0
name = "pair"
group = 6
mpe = 1
entry = "_a"
kind = "timing"
risk = 6
values = []
partner_mpe = 2
partner_entry = "_b"

[[test]]
id = 1
name = "alone"
group = 6
mpe = 1
entry = "_a"
kind = "timing"
risk = 6
values = []
"""
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "a.toml").write_text(toml)
            out = Path(d) / "t.s"
            generate_table(load_suite(d), out)
            text = out.read_text()
        self.assertIn(".dc.s 100663296, _a, _a_end, 1, 0, 1, 2000000, 2, _b, _b_end", text)
        self.assertIn(".dc.s 100663297, _a, _a_end, 1, 0, 1, 2000000, 255, 0, 0", text)
        self.assertEqual(assemble(text).returncode, 0)
