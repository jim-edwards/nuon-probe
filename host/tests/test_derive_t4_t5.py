# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
import tempfile
import unittest
from pathlib import Path

from nuonprobe.gen_timing import generate_forms, load_forms
from nuonprobe.results import derive_cache, derive_dma_rate, derive_trace

SWEEP = """
[[sweep]]
name = "main"
base = 0x40400000
strides = [4, 64]
regions = [256, 65536]
mpes = [0]

[[dma]]
name = "main_read_16"
bus = "main"
read = true
longs = 16
base = 0x40400000
mpes = [1]
"""


def load(text):
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "f.toml"
        p.write_text(text)
        return load_forms(p)


class FormsTest(unittest.TestCase):
    def test_sweep_expands_by_region_and_stride(self):
        names = [f.name for f in load(SWEEP)]
        self.assertEqual(names[:4], ["main_r256_s4", "main_r256_s64",
                                     "main_r65536_s4", "main_r65536_s64"])
        f = load(SWEEP)[3]
        self.assertEqual(f.base, 0x40400000)
        self.assertEqual(f.packets, ["ld_s ({m}),{b}", "add #64,{m}"])
        self.assertIn("and #$0000FFFF,{m}", f.per_loop)

    def test_dma_builds_command_and_waits(self):
        f = load(SWEEP)[4]
        self.assertEqual(f.name, "main_read_16")
        setup = "\n".join(f.setup)
        self.assertIn("mv_s #$00102000,r13", setup)  # 16 longs, READ
        self.assertIn("mv_s #$40400000,r13", setup)
        self.assertIn("st_s r17,mdmacptr", f.packets[0])

    def test_dma_labels_unique_per_copy(self):
        asm, _ = generate_forms(load(SWEEP)[4:], group=5)
        labels = [l[:-1] for l in asm.splitlines() if l.endswith(":")]
        self.assertEqual(len(labels), len(set(labels)))


class DeriveTest(unittest.TestCase):
    def test_cache_line_from_stride_sweep(self):
        # misses every access once the stride reaches the 32-byte line
        big = {4: 3.5, 8: 6.0, 16: 11.0, 32: 21.0, 64: 21.2, 128: 21.1}
        small = {4: 1.0, 8: 1.0, 16: 1.1, 32: 1.0, 64: 1.0, 128: 1.0}
        d = derive_cache(small, big)
        self.assertEqual(d["line_bytes"], 32)
        self.assertEqual(d["hit"], 1.0)
        self.assertEqual(d["miss"], 21.1)

    def test_dma_rate(self):
        self.assertEqual(derive_dma_rate(cycles_per_dma=100.0, longs=16),
                         {"cycles_per_dma": 100.0, "bytes_per_cycle": 0.64})


class LoopBudgetTest(unittest.TestCase):
    """Runs that miss or move a lot of data must stay under the video
    counter's ~33 ms wrap."""

    def test_sweeps_do_64_by_64_loads(self):
        for f in load(SWEEP)[:4]:
            self.assertEqual(f.repeat * f.loops, 64 * 64, f.name)

    def test_one_loop_stays_inside_its_region(self):
        # the address wraps once per loop: 256 bytes at stride 64 is 4 loads
        small, large = load(SWEEP)[1], load(SWEEP)[3]
        self.assertEqual((small.repeat, small.loops), (4, 1024))
        self.assertEqual((large.repeat, large.loops), (64, 64))

    def test_long_dmas_use_fewer_loops(self):
        text = SWEEP + '\n[[dma]]\nname = "o255"\nbus = "other"\nread = true\nlongs = 255\n' \
                       'base = 0x80400000\n\n[[dma]]\nname = "m4"\nbus = "main"\nread = true\n' \
                       'longs = 4\nbase = 0x40400000\n\n[[dma]]\nname = "m64"\nbus = "main"\n' \
                       'read = true\nlongs = 64\nbase = 0x40400000\n'
        loops = {f.name: f.loops for f in load(text)}
        self.assertEqual((loops["m4"], loops["m64"], loops["o255"]), (256, 64, 16))


class TraceTest(unittest.TestCase):
    def test_misses_and_their_ticks(self):
        # A B A, twice: B misses each time; the counter wraps at 3432
        stamps = [3300, 3349, 12, 61, 110, 205, 254]
        names = ["pass0_0A", "pass0_1B", "pass0_2A", "pass1_0A", "pass1_1B", "pass1_2A", "end"]
        d = derive_trace(dict(zip(names, stamps)), "ABA")
        self.assertEqual(d["trace_misses"], "hmhhmh")
        self.assertEqual((d["trace_hit_ticks"], d["trace_miss_ticks"]), (49, 95))

    def test_quickest_miss(self):
        names = ["pass0_0A", "pass0_1B", "pass1_0A", "pass1_1B", "end"]
        d = derive_trace(dict(zip(names, [0, 95, 144, 253, 302])), "AB")
        self.assertEqual(d["trace_misses"], "mhmh")
        self.assertEqual((d["trace_hit_ticks"], d["trace_miss_ticks"]), (49, 95))

