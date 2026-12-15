# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from nuonprobe import nuance
from nuonprobe.frames import DUMP_CHUNK, Frame
from nuonprobe.gen_timing import generate_t9
from nuonprobe.results import reassemble_dumps

ROOT = Path(__file__).resolve().parents[2]
SDK = Path(os.environ.get("NUON_SDK", Path.home() / "nuance-playtest" / "sdk" / "nuon-sdk"))
LLAMA = SDK / "vmlabs" / "bin" / "linux" / "llama"
SUITE = {"hash": 0, "tests": [{"full_id": 0x09000001, "name": "irom_ld_mpe1",
                               "values": ["bytes", "crc"], "kind": "dump"}]}


def chunk(offset, words):
    return Frame(0, DUMP_CHUNK, 0, [0x09000001, offset] + words, 0)


class ReassembleTest(unittest.TestCase):
    def test_reassembly_with_gaps(self):
        frames = [chunk(8, [3, 4]), chunk(0, [1, 2]), chunk(24, [7, 8])]
        with tempfile.TemporaryDirectory() as d:
            dumps = reassemble_dumps(frames, SUITE, d)
            data = (Path(d) / "dumps" / "irom_ld_mpe1.bin").read_bytes()
        self.assertEqual(data[:16], bytes.fromhex("00000001000000020000000300000004"))
        self.assertEqual(data[16:24], bytes(8))
        self.assertEqual(dumps["irom_ld_mpe1"]["covered"], [[0, 16], [24, 32]])
        self.assertEqual(dumps["irom_ld_mpe1"]["bytes"], 32)


class GenerateTest(unittest.TestCase):
    def test_regions_and_methods(self):
        _, tests = generate_t9()
        names = {t["name"] for t in tests}
        for n in ("irom_ld_mpe0", "irom_ld_mpe1", "irom_ld_mpe2",
                  "dtrom_ld_mpe1", "dtags_ld_mpe0", "itags_ld_mpe0", "ctlreg_lo_mpe0",
                  "ctlreg_lo_mpe1", "ctlreg_lo_mpe2", "ctlreg_hi_mpe0", "ctlreg_hi_mpe1",
                  "ctlreg_hi_mpe2", "dtrom_dma_mpe0", "irom_dma_mpe0", "irom_dma_mpe1",
                  "irom_dma_mpe2"):
            self.assertIn(n, names)
        # the DMAs that never finished on discs 1.2 and 1.3
        for n in ("irom_dma_mpe2_mpe1", "flash_mpe1", "sram0_mpe1"):
            self.assertNotIn(n, names)
        # and the ids of the others stay as they were
        ids = {t["name"]: t["id"] for t in tests}
        self.assertEqual(ids["irom_dma_mpe1"], 16 + 10 * 4 + 1)
        for t in tests:
            self.assertEqual(t["risk"], 9)
            if t["name"].startswith(("pixdma_", "pixmap_", "pixmap2_")):
                # discs 1.8 to 1.10: pixel DMA, after every dump, on MPE 2
                self.assertEqual((t["kind"], t["mpe"]), ("functional", 2))
                self.assertGreaterEqual(t["id"], 0x200)
                continue
            self.assertEqual(t["kind"], "dump")
            self.assertEqual(t["values"], ["bytes", "crc"])

    def test_local_dma_writes_from_the_region_itself(self):
        asm, _ = generate_t9()
        block = asm.split("_t9_irom_dma:")[1].split("test_done")[0]
        chunk = block.split("_chunk")[1]
        self.assertIn("mv_s #$20100348,r16\n\tst_s r19,(r16)\n\tadd #256,r19", chunk)
        self.assertNotIn("ld_s (r19)", block)

    def test_control_registers_skip_the_comm_bus_buffers(self):
        _, tests = generate_t9()
        lo = [t for t in tests if t["name"] == "ctlreg_lo_mpe1"][0]["params"]
        hi = [t for t in tests if t["name"] == "ctlreg_hi_mpe1"][0]["params"]
        self.assertLessEqual(lo["base"] + lo["size"], 0x20500800)
        self.assertGreaterEqual(hi["base"], 0x20500900)

    def test_copies_no_more_than_the_buffer_holds(self):
        asm, _ = generate_t9()
        block = asm.split("_t9_irom_ld:")[1].split("_chunk")[0]
        self.assertIn("cmp r14,r12", block)
        self.assertIn("mv_s r14,r12", block)

    def test_writes_sdram_over_the_main_bus(self):
        asm, _ = generate_t9()
        block = asm.split("_t9_irom_ld:")[1].split("_end:")[0]
        self.assertIn("btst #31,r18", block)
        self.assertIn("st_s r17,mdmacptr", block)
        self.assertIn("st_s r17,odmacptr", block)

    @unittest.skipUnless(LLAMA.exists(), "VM Labs SDK not found")
    def test_generated_source_assembles(self):
        asm, _ = generate_t9()
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "g.s"
            src.write_text(asm)
            env = dict(os.environ, VMLABS=str(SDK / "vmlabs"))
            proc = subprocess.run([str(LLAMA), "-fcoff", "-nologo", "-c", "-I",
                                   str(ROOT / "probe" / "asm"), "-o", str(Path(d) / "g.o"),
                                   str(src)], capture_output=True, text=True, env=env)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


@unittest.skipUnless(nuance.runner_available(), "Nuance libretro runner not built")
class DumpsInNuanceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not (ROOT / "build" / "nuance" / "NUON.CD").exists():
            raise unittest.SkipTest("build/nuance/NUON.CD missing: run make disc")
        cls.r = nuance.full_run()

    def test_fault_is_recorded(self):
        t = self.r["tests"]["fault_after_2_mpe1"]
        self.assertEqual(t["status"], "fault")
        self.assertEqual(t["values"]["bytes"], 512)
        self.assertIn("run_end", self.r)

    def test_bios_tables_dumped_whole(self):
        t = self.r["tests"]["bios_tables"]
        self.assertEqual(t["status"], "ok")
        self.assertEqual(t["values"]["bytes"], 0x10000)
        self.assertEqual(self.r["dumps"]["bios_tables"]["covered"], [[0, 0x10000]])
