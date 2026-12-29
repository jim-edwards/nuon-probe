# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
"""Generated assembly for tests that read clocks over the Communication Bus.

Timers and video counters live outside the MPE and are read by sending a
packet {register, 0, 0, 0} to the device and waiting for {status, data}.
llama macros cannot make unique labels, so these sequences come from here.

Register use in generated code: v1 (r4-r7) and r8-r9 for the bus, r1 for
result addresses, r10 for read data, r12 for loop counts.
"""

import argparse
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

COMM_VDG, COMM_MISCIO = 65, 69
VID_HCNT, VID_VCNT = 0x0084, 0x008C
IO_TIMERPRE, IO_TIMER0, IO_TIMER1, IO_TIMER2 = 0x0000, 0x0001, 0x0002, 0x0003

# How long to wait for a reply before recording NO_REPLY (about 200 us).
REPLY_POLLS = 2000

STAMP_FIELDS = ["vcnt", "hcnt", "vcnt2", "timerpre", "timer0", "timer1", "timer2"]
STAMP_VALUES = len(STAMP_FIELDS)

T1_LOOP = 10000


class Asm:
    def __init__(self, entry):
        self.entry = entry
        self.lines = []
        self._n = 0

    def label(self, stem):
        self._n += 1
        return f"{self.entry}_{stem}{self._n}"

    def __call__(self, line):
        self.lines.append(line if line.endswith(":") else "\t" + line)

    def comm_read(self, target, reg, dst, retry=True):
        """Read a register of a Communication Bus device into dst, or -1
        (NO_REPLY) if no reply comes. A packet already waiting is dropped
        first, and a reply from anyone but the target is dropped too, so a
        late or stray packet cannot shift later reads. The retry bit is set
        so a busy device does not turn into a failed send; without retry a
        unit that takes no packets fails the send at once."""
        drain, send, tx, rx, got, take, end = (
            self.label(s) for s in ("drain", "send", "tx", "rx", "got", "take", "end"))
        for line in (f"{drain}:", "ld_s commctl,r8", "nop", "btst #31,r8", f"bra eq,{send},nop",
                     "ld_v commrecv,v1", f"bra {drain},nop",
                     f"{send}:", f"st_s #${target | (1 << 13 if retry else 0):04X},commctl",
                     f"mv_s #${reg:04X},r4", "mv_s #0,r5", "mv_s #0,r6", "mv_s #0,r7",
                     "st_v v1,commxmit",
                     f"{tx}:", "ld_s commctl,r8", "nop", "btst #15,r8", f"bra ne,{tx},nop",
                     f"mv_s #{REPLY_POLLS},r9",
                     f"{rx}:", "ld_s commctl,r8", "nop", "btst #31,r8", f"bra ne,{got},nop",
                     "sub #1,r9", f"bra ne,{rx},nop",
                     f"mv_s #-1,{dst}", f"bra {end},nop",
                     f"{got}:", "bits #6,>>#16,r8", f"cmp #{target},r8", f"bra eq,{take},nop",
                     "ld_v commrecv,v1", f"bra {rx},nop",
                     f"{take}:", "ld_v commrecv,v1", "nop", f"mv_s r5,{dst}",
                     f"{end}:"):
            self(line)

    def comm_write(self, target, reg, src):
        """Write src to a Communication Bus device's register: the packet
        {$80000000 | register, value}. A packet already waiting is dropped
        first, as in comm_read."""
        drain, send, tx = (self.label(s) for s in ("drain", "send", "tx"))
        for line in (f"{drain}:", "ld_s commctl,r8", "nop", "btst #31,r8", f"bra eq,{send},nop",
                     "ld_v commrecv,v1", f"bra {drain},nop",
                     f"{send}:", f"st_s #${target | 1 << 13:04X},commctl",
                     f"mv_s #${0x80000000 | reg:08X},r4", f"mv_s {src},r5", "mv_s #0,r6",
                     "mv_s #0,r7", "st_v v1,commxmit",
                     f"{tx}:", "ld_s commctl,r8", "nop", "btst #15,r8", f"bra ne,{tx},nop"):
            self(line)

    def store(self, src, index):
        self(f"mv_s #RESULTS+{4 * index},r1")
        self(f"st_s {src},(r1)")

    def stamp(self, index):
        """Seven values from index on: vcnt, hcnt, vcnt again, then the timers."""
        reads = [(COMM_VDG, VID_VCNT), (COMM_VDG, VID_HCNT), (COMM_VDG, VID_VCNT),
                 (COMM_MISCIO, IO_TIMERPRE), (COMM_MISCIO, IO_TIMER0),
                 (COMM_MISCIO, IO_TIMER1), (COMM_MISCIO, IO_TIMER2)]
        for i, (target, reg) in enumerate(reads):
            self.comm_read(target, reg, "r10")
            self.store("r10", index + i)

    def short_stamp(self, index, hold=False):
        """Four values from index on: vcnt, hcnt, vcnt again, timer1. With
        hold they stay in HOLD_REGS until store_held: on MPE 0 the data cache
        keeps its lines in data RAM, over RESULTS, so a timed loop that
        misses would overwrite a stamp stored before it."""
        reads = [(COMM_VDG, VID_VCNT), (COMM_VDG, VID_HCNT), (COMM_VDG, VID_VCNT),
                 (COMM_MISCIO, IO_TIMER1)]
        for i, (target, reg) in enumerate(reads):
            self.comm_read(target, reg, "r10")
            if hold:
                self(f"mv_s r10,{HOLD_REGS[i]}")
            else:
                self.store("r10", index + i)

    def store_held(self, index):
        for i, reg in enumerate(HOLD_REGS):
            self.store(reg, index + i)

    def loop(self, count):
        top = self.label("loop")
        self(f"mv_s #{count},r12")
        self(f"{top}:")
        self("sub #1,r12")
        self(f"bra ne,{top},nop")


def test_block(entry, body, tail=(), done=True):
    """One position-independent test, from entry to entry_end. Tail lines
    (an interrupt handler, say) go after the end of the test proper."""
    asm = Asm(entry)
    body(asm)
    end = ["\ttest_done"] if done else []
    tail = [l if l.endswith(":") else "\t" + l for l in tail]
    return "\n".join(["", "\t.align.v", f"\t.export {entry}, {entry}_end", f"{entry}:",
                      *asm.lines, *end, *tail, f"{entry}_end:", ""])


def header(title):
    return "\n".join([f"; {title}", "; Generated by host/nuonprobe/gen_timing.py. Do not edit.",
                      "", '\t.include "test.i"', '\t.include "timing.i"', "", "\t.text", ""])


def t1_value_names():
    return [f"{s}_{f}" for s in "abcd" for f in STAMP_FIELDS]


def generate_t1():
    """Two stamps back to back (read cost), then two around a counted loop."""
    def body(asm):
        asm.stamp(0)
        asm.stamp(STAMP_VALUES)
        asm.stamp(2 * STAMP_VALUES)
        asm.loop(T1_LOOP)
        asm.stamp(3 * STAMP_VALUES)
    return header("T1: timebase") + test_block("_t_timebase", body)


VIDEO_CONFIG_REGS = [("vid_hlen", 0x0088), ("vid_vlen", 0x0090), ("vid_blen", 0x0100),
                     ("vid_aline", 0x0114), ("vid_alen", 0x0118)]


def generate_t0_video():
    """Video timing registers, read over the Communication Bus."""
    def body(asm):
        for i, (_, reg) in enumerate(VIDEO_CONFIG_REGS):
            asm.comm_read(COMM_VDG, reg, "r10")
            asm.store("r10", i)
    return header("T0: video configuration") + test_block("_t_video_config", body)


# T2 and T3: packets timed in counted loops ---------------------------------

TIMING_FIELDS = ["vcnt", "hcnt", "vcnt2", "timer1"]
TIMING_VALUES = [f"{s}_{f}" for s in ("body_a", "body_b", "over_a", "over_b")
                 for f in TIMING_FIELDS]

# Placeholders in packet text. The harness itself uses r1, r4-r10 and r12,
# and a timed form holds its first stamp in HOLD_REGS.
REGS = {"{a}": "r20", "{b}": "r21", "{c}": "r22", "{d}": "r23", "{m}": "r19",
        "{va}": "v6", "{vb}": "v7"}
HOLD_REGS = ("r0", "r2", "r3", "r11")
SCRATCH = 0x20100800  # data RAM the tests may load from and store to



def _init(base=SCRATCH):
    """Fresh registers. {m} (r19) and r18 point at base."""
    return ["mv_s #1,r20", "mv_s #2,r21", "mv_s #3,r22", "mv_s #4,r23",
            f"mv_s #${base:08X},r19", f"mv_s #${base:08X},r18",
            "mv_s #$10000,r24", "mv_s #$20000,r25", "mv_s #$30000,r26", "mv_s #$40000,r27",
            "mv_s #$10000,r28", "mv_s #$20000,r29", "mv_s #$30000,r30", "mv_s #$40000,r31",
            "st_s #100000,rc0", "st_s #100000,rc1", "st_s #0,rx", "st_s #0,ry"]


INIT = _init()

DMA_CMD = 0x20100400       # command structure in data RAM (vector aligned)
DMA_INTERNAL = 0x20100600  # local end of the transfer
DMA_READ = 1 << 13


@dataclass
class Form:
    name: str
    packets: list
    repeat: int = 64
    loops: int = 1024
    mpes: tuple = (0, 1, 2)
    observe: str = ""  # register to report after one untimed run (hazards)
    base: int = SCRATCH  # where {m} points
    per_loop: tuple = ()  # packets run once per loop, in both loops
    setup: tuple = ()  # lines run once before timing
    longs: int = 0  # DMA length, for the rate
    teardown: tuple = ()  # lines run once after timing
    tail: tuple = ()  # code placed after the test (interrupt handlers)
    partner_mpe: object = None
    partner_entry: str = ""


def load_forms(path):
    """[[form]] tables as they are; each [[hazard]] becomes one form per
    distance: producer, that many nops, consumer."""
    with open(path, "rb") as f:
        data = tomllib.load(f)
    forms = []
    for f in data.get("form", []):
        forms.append(Form(f["name"], list(f["packets"]), f.get("repeat", 64),
                          f.get("loops", 1024), tuple(f.get("mpes", (0, 1, 2)))))
    for h in data.get("hazard", []):
        for d in h["distances"]:
            forms.append(Form(f"{h['name']}_d{d}",
                              [h["producer"]] + ["nop"] * d + [h["consumer"]]
                              + list(h.get("after", [])),
                              h.get("repeat", 16), h.get("loops", 1024),
                              tuple(h.get("mpes", (0, 1, 2))), h.get("observe", ""),
                              setup=tuple(h.get("setup", ()))))
    for w in data.get("sweep", []):
        forms += _sweep_forms(w)
    for d in data.get("dma", []):
        forms.append(_dma_form(d))
    return forms


def _sweep_forms(w):
    """Loads at each stride, wrapping within each region size: a small region
    stays cached, a large one keeps missing."""
    forms = []
    for region in w["regions"]:
        for stride in w["strides"]:
            # The address wraps once per loop, so one loop's loads must stay
            # inside the region (disc 1.0 swept 64 loads at any stride, and a
            # 256-byte region at stride 128 covered 8 KB). The work stays at
            # 64 x 64 loads: a run that misses on every load must still fit in
            # the video counter's ~33 ms wrap.
            repeat = max(1, min(w.get("repeat", 64), region // stride))
            forms.append(Form(
                f"{w['name']}_r{region}_s{stride}",
                ["ld_s ({m}),{b}", f"add #{stride},{{m}}"],
                repeat, w.get("loops", 64) * 64 // repeat, tuple(w.get("mpes", (0,))),
                base=w["base"],
                per_loop=("sub r18,{m}", f"and #${region - 1:08X},{{m}}", "add r18,{m}")))
    return forms


def _dma_form(d):
    """One linear DMA per packet: wait until the command pointer is free,
    start the command, wait until nothing is active."""
    ctl, ptr = ("mdmactl", "mdmacptr") if d["bus"] == "main" else ("odmactl", "odmacptr")
    flags = d["longs"] << 16 | (DMA_READ if d["read"] else 0)
    internal = d.get("internal", DMA_INTERNAL)
    setup = (f"mv_s #${DMA_CMD:08X},r17",
             f"mv_s #${flags:08X},r13", "st_s r13,(r17)",
             f"mv_s #${DMA_CMD + 4:08X},r16", f"mv_s #${d['base']:08X},r13", "st_s r13,(r16)",
             f"mv_s #${DMA_CMD + 8:08X},r16", f"mv_s #${internal:08X},r13", "st_s r13,(r16)")
    packet = "\n".join(["{@p}:", f"ld_s {ctl},r13", "nop", "btst #4,r13", "bra ne,{@p},nop",
                        f"st_s r17,{ptr}",
                        "{@w}:", f"ld_s {ctl},r13", "nop", "and #$F,r13", "bra ne,{@w},nop"])
    # fewer loops for long transfers, to stay inside the video counter's wrap
    loops = 256 if d["longs"] < 64 else 64 if d["longs"] < 128 else 16
    form = Form(d["name"], [packet], d.get("repeat", 16), d.get("loops", loops),
                tuple(d.get("mpes", (1, 2))), setup=setup, longs=d["longs"])
    if "partner" in d:
        # another MPE keeps that bus busy with DMA reads meanwhile
        form.partner_mpe = d.get("partner_mpe", 2)
        form.partner_entry = f"_t5_partner_{d['partner']}"
    return form


PARTNER_DMA_BASE = {"main": 0x40410000, "other": 0x80410000}


def _partner_dma(bus):
    """DMA reads of 64 longs on one bus, one after another, until stopped."""
    ctl, ptr = ("mdmactl", "mdmacptr") if bus == "main" else ("odmactl", "odmacptr")
    flags = 64 << 16 | DMA_READ

    def body(asm):
        for line in (f"mv_s #${DMA_CMD:08X},r17",
                     f"mv_s #${flags:08X},r13", "st_s r13,(r17)",
                     f"mv_s #${DMA_CMD + 4:08X},r16",
                     f"mv_s #${PARTNER_DMA_BASE[bus]:08X},r13", "st_s r13,(r16)",
                     f"mv_s #${DMA_CMD + 8:08X},r16", f"mv_s #${DMA_INTERNAL:08X},r13",
                     "st_s r13,(r16)"):
            asm(line)
        top = asm.label("next")
        asm(f"{top}:")
        _dma_wait(asm, ctl)
        asm(f"st_s r17,{ptr}")
        act = asm.label("act")
        for line in (f"{act}:", f"ld_s {ctl},r13", "nop", "and #$F,r13", f"bra ne,{act},nop",
                     f"bra {top},nop"):
            asm(line)
    return test_block(f"_t5_partner_{bus}", body, done=False)


# T4 on MPE 0: what the data cache does with stores ------------------------

# MPE 0's data cache keeps its lines in data RAM from $20100000 (6 KB with
# the BIOS's dcachectl), over RESULTS and the usual scratch areas. These
# tests keep their own DMA commands and buffers above it.
POLICY_WRITE_CMD, POLICY_READ_CMD = 0x20101800, 0x20101840
POLICY_STAGE, POLICY_BACK = 0x20101900, 0x20101A00
POLICY_VALUES = ["fill", "after_store", "memory_after_store", "after_dma_write",
                 "memory_after_miss_store", "after_miss_store", "dcachectl",
                 "memory_after_evict"]


def _policy_dma(asm, cmd):
    """Run the DMA command at cmd, on the bus that r18's address is on."""
    asm(f"mv_s #${cmd:08X},r17")
    other, done = asm.label("odma"), asm.label("dmadone")
    asm("btst #31,r18")
    asm(f"bra ne,{other},nop")
    for ctl, ptr in (("mdmactl", "mdmacptr"), ("odmactl", "odmacptr")):
        if ctl == "odmactl":
            asm(f"{other}:")
        _dma_wait(asm, ctl)
        asm(f"st_s r17,{ptr}")
        act = asm.label("act")
        for line in (f"{act}:", f"ld_s {ctl},r13", "nop", "and #$F,r13", f"bra ne,{act},nop"):
            asm(line)
        if ctl == "mdmactl":
            asm(f"bra {done},nop")
    asm(f"{done}:")


def _policy_fill(asm, first):
    """16 words first, first + 1, ... at POLICY_STAGE."""
    top = asm.label("fill")
    for line in (f"mv_s #${POLICY_STAGE:08X},r15", f"mv_s #${first:08X},r13", "mv_s #16,r14",
                 f"{top}:", "st_s r13,(r15)", "add #4,r15", "add #1,r13", "sub #1,r14",
                 f"bra ne,{top},nop"):
        asm(line)


def _policy_evict(asm, start_reg):
    """Load 24 KB from start_reg on, a line at a time: four times the data
    cache, so every line it held, dirty or not, is replaced."""
    top = asm.label("evict")
    for line in (f"mv_s {start_reg},r15", "mv_s #768,r14", f"{top}:", "ld_s (r15),r13",
                 "add #32,r15", "sub #1,r14", f"bra ne,{top},nop"):
        asm(line)


def _policy_test():
    """Line A and line B of the runner's buffer start out holding a pattern
    written by DMA, which does not go through the cache. Then: load A, store
    to A, read A back by DMA (write-through or write-back), write A by DMA
    and load it (does the cache see it), store to B without loading it
    first (write miss), evict everything, and read A by DMA once more."""
    def body(asm):
        for line in (f"mv_s #${DUMP_PARAMS:08X},r1", "ld_s (r1),r18", "nop",
                     "add #$8000,r18", "mv_s r18,r19", "add #$1000,r19"):
            asm(line)
        _policy_fill(asm, 0xA0000000)
        for cmd, flags in ((POLICY_WRITE_CMD, 16 << 16), (POLICY_READ_CMD, 16 << 16 | DMA_READ)):
            for line in (f"mv_s #${cmd:08X},r16", f"mv_s #${flags:08X},r13", "st_s r13,(r16)",
                         f"mv_s #${cmd + 8:08X},r16",
                         f"mv_s #${POLICY_STAGE if cmd == POLICY_WRITE_CMD else POLICY_BACK:08X},r13",
                         "st_s r13,(r16)"):
                asm(line)

        def external(cmd, reg):
            asm(f"mv_s #${cmd + 4:08X},r16")
            asm(f"st_s {reg},(r16)")

        def read_back(reg, dst):
            external(POLICY_READ_CMD, reg)
            _policy_dma(asm, POLICY_READ_CMD)
            asm(f"mv_s #${POLICY_BACK:08X},r15")
            asm(f"ld_s (r15),{dst}")
            asm("nop")

        external(POLICY_WRITE_CMD, "r18")
        _policy_dma(asm, POLICY_WRITE_CMD)
        external(POLICY_WRITE_CMD, "r19")
        _policy_dma(asm, POLICY_WRITE_CMD)
        for line in ("ld_s (r18),r24", "nop",
                     "mv_s #$11111111,r13", "st_s r13,(r18)",
                     "ld_s (r18),r25", "nop"):
            asm(line)
        read_back("r18", "r26")
        _policy_fill(asm, 0xB0000000)
        external(POLICY_WRITE_CMD, "r18")
        _policy_dma(asm, POLICY_WRITE_CMD)
        for line in ("ld_s (r18),r27", "nop", "mv_s #$22222222,r13", "st_s r13,(r19)"):
            asm(line)
        read_back("r19", "r28")
        for line in ("ld_s (r19),r29", "nop", "ld_s dcachectl,r30", "nop",
                     "mv_s r18,r23", "add #$2000,r23"):
            asm(line)
        _policy_evict(asm, "r23")
        read_back("r18", "r31")
        for i, reg in enumerate(("r24", "r25", "r26", "r27", "r28", "r29", "r30", "r31")):
            asm.store(reg, i)
    return test_block("_t4_store_policy", body)


def _evict_test():
    """Leaves nothing of the runner's buffer in MPE 0's cache: the runner
    frees the buffer at the end, and a dirty line written back later would
    land in someone else's memory."""
    def body(asm):
        for line in (f"mv_s #${DUMP_PARAMS:08X},r1", "ld_s (r1),r18", "nop",
                     "mv_s r18,r23", "add #$A000,r23"):
            asm(line)
        _policy_evict(asm, "r23")
    return test_block("_t4_evict", body)


def _store_alloc_forms():
    """Stores to 64 lines (or loads, or nothing), then one timed pass of
    loads over the same lines: hits if a store miss brings its line in."""
    forms = []
    for name, offset, touch in (("store_alloc", 0x4000, "st_s r20,(r19)"),
                                ("load_alloc", 0x5000, "ld_s (r19),r13"),
                                ("cold_lines", 0x6000, None)):
        setup = [f"mv_s #${DUMP_PARAMS:08X},r1", "ld_s (r1),r19", "nop",
                 f"add #${offset:X},r19", "mv_s r19,r18"]
        if touch:
            label = f"_t4_{name}_touch"
            setup += ["mv_s #64,r14", f"{label}:", touch, "add #32,r19", "sub #1,r14",
                      f"bra ne,{label},nop", "mv_s r18,r19"]
        forms.append(Form(name, ["ld_s ({m}),{b}", "add #32,{m}"], repeat=64, loops=1,
                          mpes=(0,), setup=tuple(setup)))
    return forms


# Disc 1.6: access patterns over four lines of one set (A, B, C, D, 2 KB
# apart) whose miss rates tell the replacement policies apart. In a 3-way
# set, ABCABD misses 1/3 of the time with LRU, 2/3 with FIFO and about
# 0.45 at random; ABCAD 0.6, 0.8 and 0.43.
REPLACE_PATTERNS = ["ABCABD", "ABCAD", "ABACAD"]


def _replace_forms():
    forms = []
    for pattern in REPLACE_PATTERNS:
        packets, at = [], 0
        for i, line in enumerate(pattern):
            offset = (ord(line) - ord("A")) * 0x800
            if offset != at:
                packets.append(f"add #{offset - at},{{m}}" if offset > at
                               else f"sub #{at - offset},{{m}}")
            packets.append("ld_s ({m}),{b}")
            at = offset
        packets.append("nop")  # no mv_s straight after the last load
        forms.append(Form(f"replace_{pattern}", packets, repeat=1, loops=512, mpes=(0,),
                          base=0x40400000, per_loop=("mv_s r18,{m}",)))
    return forms


# Disc 1.7: which accesses of a pattern miss. After 16 passes to settle,
# two more passes are timed load by load: the video line counter (hcnt) is
# read before each load and once at the end, into registers, since cache
# fills land in data RAM over RESULTS. A miss shows as about 49 ticks more.
TRACE_PATTERNS = ["ABCAD", "ABACAD", "ABCABD", "ADCDBDAC", "ADCDACAB", "ABCD"]
TRACE_REGS = ["r0", "r2", "r3", "r11", "r12", "r13", "r14", "r15", "r16", "r17", "r20",
              "r22", "r23", "r24", "r25", "r26", "r27", "r28", "r29", "r30", "r31"]
TRACE_WARMUP = 16


def trace_value_names(pattern):
    return [f"pass{p}_{i}{line}" for p in range(2) for i, line in enumerate(pattern)] + ["end"]


def _trace_test(pattern):
    def step(asm, at, line):
        offset = (ord(line) - ord("A")) * 0x800
        if offset > at:
            asm(f"add #{offset - at},r19")
        elif offset < at:
            asm(f"sub #{at - offset},r19")
        return offset

    def body(asm):
        asm("mv_s #$40400000,r18")
        asm("mv_s r18,r19")
        warm = asm.label("warm")
        asm(f"mv_s #{TRACE_WARMUP},r12")
        asm(f"{warm}:")
        at = 0
        for line in pattern:
            at = step(asm, at, line)
            asm("ld_s (r19),r21")
        asm("nop")
        asm("mv_s r18,r19")
        asm("sub #1,r12")
        asm(f"bra ne,{warm},nop")
        regs = iter(TRACE_REGS)
        held = []
        for _ in range(2):
            at = 0
            for line in pattern:
                at = step(asm, at, line)
                reg = next(regs)
                asm.comm_read(COMM_VDG, VID_HCNT, reg)
                held.append(reg)
                asm("ld_s (r19),r21")
                asm("nop")
            asm("mv_s r18,r19")
        reg = next(regs)
        asm.comm_read(COMM_VDG, VID_HCNT, reg)
        held.append(reg)
        for i, reg in enumerate(held):
            asm.store(reg, i)
    return body


# Disc 1.14: what a miss leaves behind. Each step loads a fresh line X
# (its set emptied first by three other lines), then after a gap of nops
# makes a second access, Y, and the video line counter is read before X
# and after Y. Y is a word of X's line, a line already cached in another
# set, or a fresh line in another set; "set" is a line of X's own set,
# loaded after the set was emptied; "alone" has no Y, and nor has
# "dirty", whose set is emptied by stores, so X's fill writes one of
# those lines back first. A step at each
# gap, four times over, each on new lines, so a step held up by something
# else on the bus can be told from the rest; with each step's ticks, where
# in the line it started. The values go to data RAM past
# the cache's three ways and are copied to RESULTS at the end.
MISSGAP_GAPS = (0, 1, 2, 4, 8, 16, 32)
MISSGAP_REPS = 4
MISSGAP_KINDS = {"alone": None, "w0": 0, "w1": 4, "w2": 8, "w4": 16, "w7": 28,
                 "hit": "hit", "miss": "miss", "dirty": "dirty", "set": "set"}
MISSGAP_BASE = 0x40410000
MISSGAP_VALS = 0x20101A00
# An MPE 0 load past Main Bus SDRAM's 8 MB leaves MPE 0 stuck until the
# player is switched off (run 13), so these tests check their lines stay
# below it.
MAIN_SDRAM_END = 0x40800000


def _in_sdram(last):
    if last >= MAIN_SDRAM_END:
        raise ValueError(f"a load at {last:08X} is past Main Bus SDRAM")


def missgap_value_names():
    return [f"{v}{g}_r{r}" for r in range(MISSGAP_REPS) for g in MISSGAP_GAPS
            for v in ("g", "at")]


def _missgap_test(index, kind):
    y = MISSGAP_KINDS[kind]
    # each kind's own lines, so none is cached from the kind before
    base = MISSGAP_BASE + index * 0x1000
    _in_sdram(base + MISSGAP_REPS * len(MISSGAP_GAPS) * 0x40 + 0x60800)

    def evict(asm, reg, store=False):
        # three lines of the same set, a way size apart and far off
        for k in (1, 2, 3):
            asm(f"mv_s #${k * 0x20000:X},r14")
            asm(f"add {reg},r14")
            asm("st_s r21,(r14)" if store else "ld_s (r14),r21")
            asm("nop")

    def body(asm):
        asm(f"mv_s #${base:08X},r19")
        asm(f"mv_s #${MISSGAP_VALS:08X},r16")
        asm(f"mv_s #{MISSGAP_REPS},r17")
        rep = asm.label("rep")
        asm(f"{rep}:")
        for g in MISSGAP_GAPS:
            # X, and the other line (in the next set) for hit and miss
            asm("copy r19,r20")
            if isinstance(y, int):
                asm(f"add #{y},r20")
            elif y in ("hit", "miss"):
                asm("add #$20,r20")
            elif y == "set":
                asm("add #$800,r20")
            evict(asm, "r19", y == "dirty")
            if y == "miss":
                evict(asm, "r20")
            elif y in ("hit", "set"):
                asm("ld_s (r20),r22")
                asm("nop")
            # a store miss's fill goes on after the store: let it land
            wait = asm.label("wait")
            for line in ("mv_s #64,r14", f"{wait}:", "sub #1,r14", f"bra ne,{wait},nop"):
                asm(line)
            asm.comm_read(COMM_VDG, VID_HCNT, "r13")
            asm("ld_s (r19),r21")
            for _ in range(g):
                asm("nop")
            if y not in (None, "dirty"):
                asm("ld_s (r20),r22")
            asm("nop")
            asm.comm_read(COMM_VDG, VID_HCNT, "r10")
            pos = asm.label("pos")
            for line in ("sub r13,r10", f"bra ge,{pos},nop", "add #3432,r10", f"{pos}:",
                         "st_s r10,(r16)", "add #4,r16", "st_s r13,(r16)", "add #4,r16",
                         "add #$40,r19"):
                asm(line)
        asm("sub #1,r17")
        asm(f"bra ne,{rep},nop")
        copy = asm.label("copy")
        n = len(missgap_value_names())
        for line in (f"mv_s #${MISSGAP_VALS:08X},r15", "mv_s #RESULTS,r1", f"mv_s #{n},r14",
                     f"{copy}:", "ld_s (r15),r13", "nop", "st_s r13,(r1)", "add #4,r15",
                     "add #4,r1", "sub #1,r14", f"bra ne,{copy},nop"):
            asm(line)
    return body


# Disc 1.14: is it the display's fetch that holds misses up? vidbus_off
# turns the VDG's main channel, overlay and sub-picture off (vidCtrl bits
# 7, 15 and 24) for the test, vidbus_on leaves them; both put vidCtrl back
# as it was at the end. Each makes 24 misses, stamped as missgap's are
# (alone, no gap), then times loops of loads: round eight lines of one set
# (every load misses), along fresh lines at strides of 4, 8 and 16 bytes,
# and replace_ABCAD's pattern.
VIDBUS_STEPS = 24
VIDBUS_LOOP = 64
VIDBUS_LOOPS = ("ways8", "s4", "s8", "s16", "ABCAD")
VID_CTRL = 0x0000
VIDBUS_OFF_MASK = (1 << 7) | (1 << 15) | (1 << 24)


def vidbus_value_names():
    return (["vidctrl"] + [f"{v}{i}" for i in range(VIDBUS_STEPS) for v in ("t", "at")]
            + [f"loop_{name}" for name in VIDBUS_LOOPS])


def _vidbus_test(index, off):
    base = MISSGAP_BASE + 0x10000 + index * 0x2000
    # the loops' lines, well away from the steps' and the other test's
    lines = 0x40600000 + index * 0x8000
    _in_sdram(base + VIDBUS_STEPS * 0x40 + 0x60000)
    _in_sdram(lines + 0x7000)

    def body(asm):
        asm.comm_read(COMM_VDG, VID_CTRL, "r23")
        asm(f"mv_s #${MISSGAP_VALS:08X},r16")
        asm("st_s r23,(r16)")
        asm("add #4,r16")
        if off:
            asm(f"mv_s #${~VIDBUS_OFF_MASK & 0xFFFFFFFF:08X},r24")
            asm("and r23,r24")
            asm.comm_write(COMM_VDG, VID_CTRL, "r24")
            # a couple of lines for the fetch to stop
            wait = asm.label("off")
            for line in ("mv_s #4000,r14", f"{wait}:", "sub #1,r14", f"bra ne,{wait},nop"):
                asm(line)
        asm(f"mv_s #${base:08X},r19")
        asm(f"mv_s #{VIDBUS_STEPS},r17")
        step = asm.label("step")
        asm(f"{step}:")
        for k in (1, 2, 3):
            for line in (f"mv_s #${k * 0x20000:X},r14", "add r19,r14", "ld_s (r14),r21", "nop"):
                asm(line)
        asm.comm_read(COMM_VDG, VID_HCNT, "r13")
        asm("ld_s (r19),r21")
        asm("nop")
        asm.comm_read(COMM_VDG, VID_HCNT, "r10")
        pos = asm.label("pos")
        for line in ("sub r13,r10", f"bra ge,{pos},nop", "add #3432,r10", f"{pos}:",
                     "st_s r10,(r16)", "add #4,r16", "st_s r13,(r16)", "add #4,r16",
                     "add #$40,r19", "sub #1,r17", f"bra ne,{step},nop"):
            asm(line)
        def timed(name, setup, body, count):
            for line in setup:
                asm(line)
            asm.comm_read(COMM_VDG, VID_HCNT, "r13")
            asm(f"mv_s #{count},r17")
            loop = asm.label(name)
            asm(f"{loop}:")
            for line in body:
                asm(line)
            asm("sub #1,r17")
            asm(f"bra ne,{loop},nop")
            asm.comm_read(COMM_VDG, VID_HCNT, "r10")
            pos = asm.label("pos")
            for line in ("sub r13,r10", f"bra ge,{pos},nop", "add #3432,r10", f"{pos}:",
                         "st_s r10,(r16)", "add #4,r16"):
                asm(line)

        # 64 misses in a row: eight lines of one set, round and round
        timed("ways8", (f"mv_s #${lines:08X},r19", "copy r19,r18"),
              ["ld_s (r19),r21", "add #$800,r19"] * 8 + ["mv_s r18,r19"], VIDBUS_LOOP // 8)
        # 64 loads along fresh lines, 16 to a loop as the sweeps' are
        for stride in (4, 8, 16):
            timed(f"s{stride}", (f"mv_s #${lines + 0x4000 + stride * 0x100:08X},r19",),
                  ["ld_s (r19),r21", f"add #{stride},r19"] * 16, 4)
        # replace_ABCAD, 16 times: lines 2 KB apart in one set
        timed("ABCAD", (f"mv_s #${lines + 0x5000:08X},r19", "copy r19,r18"),
              ["ld_s (r19),r21", "add #2048,r19", "ld_s (r19),r21", "add #2048,r19",
               "ld_s (r19),r21", "sub #4096,r19", "ld_s (r19),r21", "add #6144,r19",
               "ld_s (r19),r21", "nop", "mv_s r18,r19"], 16)
        if off:
            asm.comm_write(COMM_VDG, VID_CTRL, "r23")
        copy = asm.label("copy")
        n = len(vidbus_value_names())
        for line in (f"mv_s #${MISSGAP_VALS:08X},r15", "mv_s #RESULTS,r1", f"mv_s #{n},r14",
                     f"{copy}:", "ld_s (r15),r13", "nop", "st_s r13,(r1)", "add #4,r15",
                     "add #4,r1", "sub #1,r14", f"bra ne,{copy},nop"):
            asm(line)
    return body


# Disc 1.15: where in a line the display holds a miss up. Each step
# empties a fresh line's set (three other lines), waits until the video
# line counter is at or just past its target, then times a load of the
# line, stamped as missgap's are. The targets step 3 ticks at a time, a
# quarter of a line to a test; each value is the ticks (bits 31-22), the
# line counter (21-12) and the pixel counter the load started at (11-0).
# vidmap_off is the first quarter with the display off.
#
# Disc 1.16: vidpair_* time two misses in packets one after the other the
# same way, over the second quarter: the next line (the same SDRAM row),
# or a line 64 KB and a line on (another row). vidstream_* time 4 or 8
# misses to lines one after the other, in packets one after the other.
VIDMAP_STEPS = 286
VIDMAP_STEP = 3
VIDMAP_WINDOW = 64
VIDMAP_PARTS = ("on0", "on1", "on2", "on3", "off0", "pair_next1", "pair_far1",
                "stream4_1", "stream8_1")
VIDPAIR_SECOND = {"next": 0x20, "far": 0x10020}


def vidmap_value_names():
    return [f"s{i}" for i in range(VIDMAP_STEPS)]


def _vidmap_test(index, part):
    off = part.startswith("off")
    second = VIDPAIR_SECOND[part[5:-1]] if part.startswith("pair_") else None
    stream = int(part[6:-2]) if part.startswith("stream") else 0
    start = int(part[-1]) * VIDMAP_STEPS * VIDMAP_STEP
    base = 0x40480000 + index * 0x8000
    step_bytes, evict_apart = 0x40, 0x20000
    if stream:
        # each step's lines, and the lines that empty their sets, apart
        base = 0x40500000 + (index - VIDMAP_PARTS.index("stream4_1")) * 0x30000
        step_bytes, evict_apart = 0x200, 0x80000
    _in_sdram(base + VIDMAP_STEPS * step_bytes + 3 * evict_apart + (second or 0))

    def body(asm):
        if off:
            asm.comm_read(COMM_VDG, VID_CTRL, "r23")
            asm(f"mv_s #${~VIDBUS_OFF_MASK & 0xFFFFFFFF:08X},r24")
            asm("and r23,r24")
            asm.comm_write(COMM_VDG, VID_CTRL, "r24")
        asm(f"mv_s #${base:08X},r19")
        asm(f"mv_s #${MISSGAP_VALS:08X},r16")
        asm(f"mv_s #{start},r18")
        asm(f"mv_s #{VIDMAP_STEPS},r17")
        step = asm.label("step")
        asm(f"{step}:")
        if second is not None:
            asm(f"mv_s #${second:X},r20")
            asm("add r19,r20")
        lines = ["r19"] + (["r20"] if second is not None else [])
        # registers the counter reads leave alone
        for i, reg in zip(range(1, stream), ("r20", "r22", "r25", "r26", "r27", "r28", "r29")):
            lines.append(reg)
            asm(f"mv_s #{32 * i},{reg}")
            asm(f"add r19,{reg}")
        for reg in lines:
            for k in (1, 2, 3):
                for line in (f"mv_s #${k * evict_apart:X},r14", f"add {reg},r14",
                             "ld_s (r14),r21", "nop"):
                    asm(line)
        # wait for the target: (hcnt - target) mod a line under the window
        spin = asm.label("spin")
        asm(f"{spin}:")
        asm.comm_read(COMM_VDG, VID_HCNT, "r13")
        wrap = asm.label("wrap")
        for line in ("copy r13,r14", "sub r18,r14", f"bra ge,{wrap},nop", "add #3432,r14",
                     f"{wrap}:", f"cmp #{VIDMAP_WINDOW},r14", f"bra ge,{spin},nop"):
            asm(line)
        for reg in lines:
            asm(f"ld_s ({reg}),r21")
        asm("nop")
        asm.comm_read(COMM_VDG, VID_HCNT, "r10")
        asm.comm_read(COMM_VDG, VID_VCNT, "r12")
        pos = asm.label("pos")
        for line in ("sub r13,r10", f"bra ge,{pos},nop", "add #3432,r10", f"{pos}:",
                     "asl #22,r10", "asl #12,r12", "or r12,r10", "or r13,r10",
                     "st_s r10,(r16)", "add #4,r16", f"add #${step_bytes:X},r19",
                     f"add #{VIDMAP_STEP},r18", "sub #1,r17", f"bra ne,{step},nop"):
            asm(line)
        if off:
            asm.comm_write(COMM_VDG, VID_CTRL, "r23")
        copy = asm.label("copy")
        n = len(vidmap_value_names())
        for line in (f"mv_s #${MISSGAP_VALS:08X},r15", "mv_s #RESULTS,r1", f"mv_s #{n},r14",
                     f"{copy}:", "ld_s (r15),r13", "nop", "st_s r13,(r1)", "add #4,r15",
                     "add #4,r1", "sub #1,r14", f"bra ne,{copy},nop"):
            asm(line)
    return body


# vidsweep_*: a sweep of 16 misses at a stride, `ld_s` and `add` as the
# bench's sweeps are, timed from a place in the line on, as vidmap's
# single misses are: does a stream of misses lock into one place in the
# display's round, as MAME's do, or not?  Each step's lines are fresh; the
# cache is filled with clean lines first, so no miss writes a line back.
# The steps start 7 ticks apart, which visits every place in a round of 64.
VIDSWEEP_STEPS = 128
VIDSWEEP_STEP = 7
VIDSWEEP_MISSES = 16
VIDSWEEP_PARTS = ("on_s32", "on_s128", "on_s256", "off_s128")
VIDSWEEP_BASE = 0x40600000
VIDSWEEP_CLEAN = 0x40780000


def vidsweep_value_names():
    return [f"s{i}" for i in range(VIDSWEEP_STEPS)]


def _vidsweep_test(index, part):
    off = part.startswith("off")
    stride = int(part.split("_s")[1])
    base = VIDSWEEP_BASE
    _in_sdram(base + VIDSWEEP_STEPS * VIDSWEEP_MISSES * stride)
    _in_sdram(VIDSWEEP_CLEAN + 0x1800)
    # 1000 ticks from the line's start: the steady part of the picture
    start = 1000

    def body(asm):
        if off:
            asm.comm_read(COMM_VDG, VID_CTRL, "r23")
            asm(f"mv_s #${~VIDBUS_OFF_MASK & 0xFFFFFFFF:08X},r24")
            asm("and r23,r24")
            asm.comm_write(COMM_VDG, VID_CTRL, "r24")
        # three clean lines in every set, twice over
        clean = asm.label("clean")
        for line in (f"mv_s #${VIDSWEEP_CLEAN:08X},r19", "mv_s #384,r17", f"{clean}:",
                     "ld_s (r19),r21", "add #32,r19", "sub #1,r17", f"bra ne,{clean},nop"):
            asm(line)
        clean2 = asm.label("clean2")
        for line in (f"mv_s #${VIDSWEEP_CLEAN:08X},r19", "mv_s #192,r17", f"{clean2}:",
                     "ld_s (r19),r21", "add #32,r19", "sub #1,r17", f"bra ne,{clean2},nop"):
            asm(line)
        asm(f"mv_s #${base:08X},r19")
        asm(f"mv_s #${MISSGAP_VALS:08X},r16")
        asm(f"mv_s #{start},r18")
        asm(f"mv_s #{VIDSWEEP_STEPS},r17")
        step = asm.label("step")
        asm(f"{step}:")
        spin = asm.label("spin")
        asm(f"{spin}:")
        asm.comm_read(COMM_VDG, VID_HCNT, "r13")
        wrap = asm.label("wrap")
        for line in ("copy r13,r14", "sub r18,r14", f"bra ge,{wrap},nop", "add #3432,r14",
                     f"{wrap}:", f"cmp #{VIDMAP_WINDOW},r14", f"bra ge,{spin},nop"):
            asm(line)
        for _ in range(VIDSWEEP_MISSES):
            asm("ld_s (r19),r21")
            asm(f"add #{stride},r19")
        asm("nop")
        asm.comm_read(COMM_VDG, VID_HCNT, "r10")
        asm.comm_read(COMM_VDG, VID_VCNT, "r12")
        pos = asm.label("pos")
        for line in ("sub r13,r10", f"bra ge,{pos},nop", "add #3432,r10", f"{pos}:",
                     "asl #22,r10", "asl #12,r12", "or r12,r10", "or r13,r10",
                     "st_s r10,(r16)", "add #4,r16",
                     f"add #{VIDSWEEP_STEP},r18", "sub #1,r17", f"bra ne,{step},nop"):
            asm(line)
        if off:
            asm.comm_write(COMM_VDG, VID_CTRL, "r23")
        copy = asm.label("copy")
        n = len(vidsweep_value_names())
        for line in (f"mv_s #${MISSGAP_VALS:08X},r15", "mv_s #RESULTS,r1", f"mv_s #{n},r14",
                     f"{copy}:", "ld_s (r15),r13", "nop", "st_s r13,(r1)", "add #4,r15",
                     "add #4,r1", "sub #1,r14", f"bra ne,{copy},nop"):
            asm(line)
    return body


# vidrun_*: runs of 1 to 16 misses at a stride from 16 places 4 ticks
# apart: the difference between runs of k and k + 1 from one place is the
# time of the run's last miss.  Value i is the run of 1 + i // 16 misses
# from place i % 16.  Two tests at stride 128 on different lines show
# whether the same run takes the same time.
VIDRUN_PLACES = 16
VIDRUN_PLACE_STEP = 4
VIDRUN_MAX = 16
VIDRUN_PARTS = ("s128a", "s128b", "s32a")
VIDRUN_BASE = 0x40680000


def vidrun_value_names():
    return [f"k{1 + i // VIDRUN_PLACES}p{i % VIDRUN_PLACES}" for i in range(VIDRUN_PLACES * VIDRUN_MAX)]


def _vidrun_test(index, part):
    stride = int(part[1:-1])
    base = VIDRUN_BASE + index * 0x40000
    total = VIDRUN_PLACES * sum(range(1, VIDRUN_MAX + 1)) * stride
    _in_sdram(base + total)
    start = 1000

    def body(asm):
        for count in (384, 192):
            clean = asm.label("clean")
            for line in (f"mv_s #${VIDSWEEP_CLEAN:08X},r19", f"mv_s #{count},r17", f"{clean}:",
                         "ld_s (r19),r21", "add #32,r19", "sub #1,r17", f"bra ne,{clean},nop"):
                asm(line)
        asm(f"mv_s #${base:08X},r19")
        asm(f"mv_s #${MISSGAP_VALS:08X},r16")
        for k in range(1, VIDRUN_MAX + 1):
            asm(f"mv_s #{start},r18")
            asm(f"mv_s #{VIDRUN_PLACES},r17")
            step = asm.label("step")
            asm(f"{step}:")
            spin = asm.label("spin")
            asm(f"{spin}:")
            asm.comm_read(COMM_VDG, VID_HCNT, "r13")
            wrap = asm.label("wrap")
            for line in ("copy r13,r14", "sub r18,r14", f"bra ge,{wrap},nop", "add #3432,r14",
                         f"{wrap}:", f"cmp #{VIDMAP_WINDOW},r14", f"bra ge,{spin},nop"):
                asm(line)
            for _ in range(k):
                asm("ld_s (r19),r21")
                asm(f"add #{stride},r19")
            asm("nop")
            asm.comm_read(COMM_VDG, VID_HCNT, "r10")
            asm.comm_read(COMM_VDG, VID_VCNT, "r12")
            pos = asm.label("pos")
            for line in ("sub r13,r10", f"bra ge,{pos},nop", "add #3432,r10", f"{pos}:",
                         "asl #22,r10", "asl #12,r12", "or r12,r10", "or r13,r10",
                         "st_s r10,(r16)", "add #4,r16",
                         f"add #{VIDRUN_PLACE_STEP},r18", "sub #1,r17", f"bra ne,{step},nop"):
                asm(line)
        copy = asm.label("copy")
        n = len(vidrun_value_names())
        for line in (f"mv_s #${MISSGAP_VALS:08X},r15", "mv_s #RESULTS,r1", f"mv_s #{n},r14",
                     f"{copy}:", "ld_s (r15),r13", "nop", "st_s r13,(r1)", "add #4,r15",
                     "add #4,r1", "sub #1,r14", f"bra ne,{copy},nop"):
            asm(line)
    return body


# vidgap: runs of 12 misses at stride 128, in a loop with 0 to 15 nops,
# 16 runs each, from places 4 ticks apart.  The gap moves where in the
# display's 16-tick round each miss of a run starts: a hold that goes only
# by that place shows as a run time that goes by the gap.  Value i is gap
# i // 16, place i % 16.
VIDGAP_MISSES = 12
VIDGAP_GAPS = 16
VIDGAP_BASE = 0x40740000


def vidgap_value_names():
    return [f"g{i // VIDRUN_PLACES}p{i % VIDRUN_PLACES}" for i in range(VIDRUN_PLACES * VIDGAP_GAPS)]


def _vidgap_test():
    stride = 128
    base = VIDGAP_BASE
    _in_sdram(base + VIDRUN_PLACES * VIDGAP_GAPS * VIDGAP_MISSES * stride)
    start = 1000

    def body(asm):
        for count in (384, 192):
            clean = asm.label("clean")
            for line in (f"mv_s #${VIDSWEEP_CLEAN:08X},r19", f"mv_s #{count},r17", f"{clean}:",
                         "ld_s (r19),r21", "add #32,r19", "sub #1,r17", f"bra ne,{clean},nop"):
                asm(line)
        asm(f"mv_s #${base:08X},r19")
        asm(f"mv_s #${MISSGAP_VALS:08X},r16")
        for gap in range(VIDGAP_GAPS):
            asm(f"mv_s #{start},r18")
            asm(f"mv_s #{VIDRUN_PLACES},r17")
            step = asm.label("step")
            asm(f"{step}:")
            spin = asm.label("spin")
            asm(f"{spin}:")
            asm.comm_read(COMM_VDG, VID_HCNT, "r13")
            wrap = asm.label("wrap")
            for line in ("copy r13,r14", "sub r18,r14", f"bra ge,{wrap},nop", "add #3432,r14",
                         f"{wrap}:", f"cmp #{VIDMAP_WINDOW},r14", f"bra ge,{spin},nop"):
                asm(line)
            # a loop, to fit instruction RAM: its sub and branch add to every gap
            run = asm.label("run")
            asm(f"mv_s #{VIDGAP_MISSES},r11")
            asm(f"{run}:")
            asm("ld_s (r19),r21")
            asm(f"add #{stride},r19")
            for _ in range(gap):
                asm("nop")
            asm("sub #1,r11")
            asm(f"bra ne,{run},nop")
            asm("nop")
            asm.comm_read(COMM_VDG, VID_HCNT, "r10")
            asm.comm_read(COMM_VDG, VID_VCNT, "r12")
            pos = asm.label("pos")
            for line in ("sub r13,r10", f"bra ge,{pos},nop", "add #3432,r10", f"{pos}:",
                         "asl #22,r10", "asl #12,r12", "or r12,r10", "or r13,r10",
                         "st_s r10,(r16)", "add #4,r16",
                         f"add #{VIDRUN_PLACE_STEP},r18", "sub #1,r17", f"bra ne,{step},nop"):
                asm(line)
        copy = asm.label("copy")
        n = len(vidgap_value_names())
        for line in (f"mv_s #${MISSGAP_VALS:08X},r15", "mv_s #RESULTS,r1", f"mv_s #{n},r14",
                     f"{copy}:", "ld_s (r15),r13", "nop", "st_s r13,(r1)", "add #4,r15",
                     "add #4,r1", "sub #1,r14", f"bra ne,{copy},nop"):
            asm(line)
    return body


# vidhold_*: a miss, a gap of 0 to 28 nops, then a second miss, from 16
# places 4 ticks apart, and one miss alone from the same places: how long
# the second miss takes, given how long ago the first let the bus go.
# Value i is gap VIDHOLD_GAPS[i // 16] (None: the miss alone), place i % 16.
VIDHOLD_GAPS = (None, 0, 1, 2, 3, 4, 5, 6, 8, 10, 12, 14, 16, 20, 24, 28)
VIDHOLD_PARTS = ("on", "off")
VIDHOLD_BASE = 0x407A0000


def vidhold_value_names():
    names = []
    for i in range(VIDRUN_PLACES * len(VIDHOLD_GAPS)):
        gap = VIDHOLD_GAPS[i // VIDRUN_PLACES]
        names.append(f"{'single' if gap is None else f'g{gap}'}p{i % VIDRUN_PLACES}")
    return names


def _vidhold_test(index, part):
    off = part == "off"
    stride = 128
    base = VIDHOLD_BASE + index * 0x10000
    _in_sdram(base + VIDRUN_PLACES * len(VIDHOLD_GAPS) * 2 * stride)
    start = 1000

    def body(asm):
        if off:
            asm.comm_read(COMM_VDG, VID_CTRL, "r23")
            asm(f"mv_s #${~VIDBUS_OFF_MASK & 0xFFFFFFFF:08X},r24")
            asm("and r23,r24")
            asm.comm_write(COMM_VDG, VID_CTRL, "r24")
        for count in (384, 192):
            clean = asm.label("clean")
            for line in (f"mv_s #${VIDSWEEP_CLEAN:08X},r19", f"mv_s #{count},r17", f"{clean}:",
                         "ld_s (r19),r21", "add #32,r19", "sub #1,r17", f"bra ne,{clean},nop"):
                asm(line)
        asm(f"mv_s #${base:08X},r19")
        asm(f"mv_s #${MISSGAP_VALS:08X},r16")
        for gap in VIDHOLD_GAPS:
            asm(f"mv_s #{start},r18")
            asm(f"mv_s #{VIDRUN_PLACES},r17")
            step = asm.label("step")
            asm(f"{step}:")
            spin = asm.label("spin")
            asm(f"{spin}:")
            asm.comm_read(COMM_VDG, VID_HCNT, "r13")
            wrap = asm.label("wrap")
            for line in ("copy r13,r14", "sub r18,r14", f"bra ge,{wrap},nop", "add #3432,r14",
                         f"{wrap}:", f"cmp #{VIDMAP_WINDOW},r14", f"bra ge,{spin},nop"):
                asm(line)
            asm("ld_s (r19),r21")
            asm(f"add #{stride},r19")
            if gap is not None:
                for _ in range(gap):
                    asm("nop")
                asm("ld_s (r19),r21")
                asm(f"add #{stride},r19")
            asm("nop")
            asm.comm_read(COMM_VDG, VID_HCNT, "r10")
            asm.comm_read(COMM_VDG, VID_VCNT, "r12")
            pos = asm.label("pos")
            for line in ("sub r13,r10", f"bra ge,{pos},nop", "add #3432,r10", f"{pos}:",
                         "asl #22,r10", "asl #12,r12", "or r12,r10", "or r13,r10",
                         "st_s r10,(r16)", "add #4,r16",
                         f"add #{VIDRUN_PLACE_STEP},r18", "sub #1,r17", f"bra ne,{step},nop"):
                asm(line)
        if off:
            asm.comm_write(COMM_VDG, VID_CTRL, "r23")
        copy = asm.label("copy")
        n = len(vidhold_value_names())
        for line in (f"mv_s #${MISSGAP_VALS:08X},r15", "mv_s #RESULTS,r1", f"mv_s #{n},r14",
                     f"{copy}:", "ld_s (r15),r13", "nop", "st_s r13,(r1)", "add #4,r15",
                     "add #4,r1", "sub #1,r14", f"bra ne,{copy},nop"):
            asm(line)
    return body


# vidk_*: runs of k misses at stride 128 from 128 places 7 ticks apart,
# as vidsweep's, which visits every place in the display's round of 64
# twice: a map of each run's time by where it starts.  The difference
# between runs of k and k - 1 from one place is the time of the run's
# k-th miss.  Each test has two run lengths that add up to 17.
VIDK_PAIRS = tuple((k, 17 - k) for k in range(1, 9))
VIDK_BASE = 0x40600000


def vidk_value_names(ks):
    return [f"k{k}s{i}" for k in ks for i in range(VIDSWEEP_STEPS)]


def _vidk_test(ks):
    stride = 128
    _in_sdram(VIDK_BASE + VIDSWEEP_STEPS * sum(ks) * stride)
    start = 1000

    def body(asm):
        for count in (384, 192):
            clean = asm.label("clean")
            for line in (f"mv_s #${VIDSWEEP_CLEAN:08X},r19", f"mv_s #{count},r17", f"{clean}:",
                         "ld_s (r19),r21", "add #32,r19", "sub #1,r17", f"bra ne,{clean},nop"):
                asm(line)
        asm(f"mv_s #${VIDK_BASE:08X},r19")
        asm(f"mv_s #${MISSGAP_VALS:08X},r16")
        for k in ks:
            asm(f"mv_s #{start},r18")
            asm(f"mv_s #{VIDSWEEP_STEPS},r17")
            step = asm.label("step")
            asm(f"{step}:")
            spin = asm.label("spin")
            asm(f"{spin}:")
            asm.comm_read(COMM_VDG, VID_HCNT, "r13")
            wrap = asm.label("wrap")
            for line in ("copy r13,r14", "sub r18,r14", f"bra ge,{wrap},nop", "add #3432,r14",
                         f"{wrap}:", f"cmp #{VIDMAP_WINDOW},r14", f"bra ge,{spin},nop"):
                asm(line)
            for _ in range(k):
                asm("ld_s (r19),r21")
                asm(f"add #{stride},r19")
            asm("nop")
            asm.comm_read(COMM_VDG, VID_HCNT, "r10")
            asm.comm_read(COMM_VDG, VID_VCNT, "r12")
            pos = asm.label("pos")
            for line in ("sub r13,r10", f"bra ge,{pos},nop", "add #3432,r10", f"{pos}:",
                         "asl #22,r10", "asl #12,r12", "or r12,r10", "or r13,r10",
                         "st_s r10,(r16)", "add #4,r16",
                         f"add #{VIDSWEEP_STEP},r18", "sub #1,r17", f"bra ne,{step},nop"):
                asm(line)
        copy = asm.label("copy")
        n = len(vidk_value_names(ks))
        for line in (f"mv_s #${MISSGAP_VALS:08X},r15", "mv_s #RESULTS,r1", f"mv_s #{n},r14",
                     f"{copy}:", "ld_s (r15),r13", "nop", "st_s r13,(r1)", "add #4,r15",
                     "add #4,r1", "sub #1,r14", f"bra ne,{copy},nop"):
            asm(line)
    return body


# Disc 1.14: SDRAM rows. With the display off (as vidbus_off), MPE 0 loads
# fresh lines in a row at a stride from 32 bytes to 4 KB, 32 misses each:
# a miss in the row the last one opened is quicker. Then two streams far
# apart in turn (P, Q, P+32, Q+32, ...): if each bank keeps a row open,
# streams in different banks stay quick. b2b_near and b2b_far load two
# fresh lines in packets one after the other, the next line or one 1 MB
# on, against stride_32's packet between.
SDROW_STRIDES = (32, 64, 128, 256, 512, 1024, 2048, 4096)
SDROW_APART = (0x800, 0x1000, 0x2000, 0x4000, 0x8000, 0x10000, 0x40000, 0x100000)
SDROW_MISSES = 32
# sdrow_idle: a miss, an idle wait (a loop of k turns), then a miss in the
# same row, stamped alone: how long does the row stay open?
SDROW_IDLE = (0, 4, 8, 16, 32, 64, 128, 256)
SDROW_IDLE_REPS = 4


def sdrow_value_names(part):
    if part == "idle":
        return (["vidctrl"] + [f"{v}{k}_r{r}" for r in range(SDROW_IDLE_REPS) for k in SDROW_IDLE
                               for v in ("t", "at")] + ["turn_ticks"])
    if part == "stride":
        return ["vidctrl"] + [f"stride_{d}" for d in SDROW_STRIDES] + ["b2b_near", "b2b_far"]
    return ["vidctrl"] + [f"apart_{d:x}" for d in SDROW_APART]


def _sdrow_test(part):
    def body(asm):
        asm.comm_read(COMM_VDG, VID_CTRL, "r23")
        asm(f"mv_s #${MISSGAP_VALS:08X},r16")
        asm("st_s r23,(r16)")
        asm("add #4,r16")
        asm(f"mv_s #${~VIDBUS_OFF_MASK & 0xFFFFFFFF:08X},r24")
        asm("and r23,r24")
        asm.comm_write(COMM_VDG, VID_CTRL, "r24")
        wait = asm.label("off")
        for line in ("mv_s #4000,r14", f"{wait}:", "sub #1,r14", f"bra ne,{wait},nop"):
            asm(line)

        def timed(name, start, body):
            for line in start:
                asm(line)
            asm.comm_read(COMM_VDG, VID_HCNT, "r13")
            asm(f"mv_s #{SDROW_MISSES // 4},r17")
            loop = asm.label(name)
            asm(f"{loop}:")
            for _ in range(4):
                for line in body:
                    asm(line)
            asm("sub #1,r17")
            asm(f"bra ne,{loop},nop")
            asm.comm_read(COMM_VDG, VID_HCNT, "r10")
            pos = asm.label("pos")
            for line in ("sub r13,r10", f"bra ge,{pos},nop", "add #3432,r10", f"{pos}:",
                         "st_s r10,(r16)", "add #4,r16"):
                asm(line)

        # each loop on lines of its own, all in Main Bus SDRAM's 8 MB
        for i, d in enumerate(SDROW_STRIDES if part == "stride" else ()):
            _in_sdram(0x40500000 + i * 0x20000 + SDROW_MISSES * d)
            timed(f"st{d}", (f"mv_s #${0x40500000 + i * 0x20000:08X},r19", f"mv_s #{d},r18"),
                  ["ld_s (r19),r21", "add r18,r19"])
        if part == "idle":
            # each step on its own row, the second line the next one
            _in_sdram(0x40640000 + SDROW_IDLE_REPS * len(SDROW_IDLE) * 0x400)
            asm("mv_s #$40640000,r18")
            asm(f"mv_s #{SDROW_IDLE_REPS},r17")
            rep = asm.label("rep")
            asm(f"{rep}:")
            for k in SDROW_IDLE:
                asm("copy r18,r19")
                asm("ld_s (r19),r21")
                asm("nop")
                if k:
                    idle = asm.label("idle")
                    for line in (f"mv_s #{k},r14", f"{idle}:", "sub #1,r14", f"bra ne,{idle},nop"):
                        asm(line)
                asm("add #32,r19")
                asm.comm_read(COMM_VDG, VID_HCNT, "r13")
                asm("ld_s (r19),r21")
                asm("nop")
                asm.comm_read(COMM_VDG, VID_HCNT, "r10")
                pos = asm.label("pos")
                for line in ("sub r13,r10", f"bra ge,{pos},nop", "add #3432,r10", f"{pos}:",
                             "st_s r10,(r16)", "add #4,r16", "st_s r13,(r16)", "add #4,r16",
                             "add #$400,r18"):
                    asm(line)
            asm("sub #1,r17")
            asm(f"bra ne,{rep},nop")
            # what one turn of the idle loop takes: 256 turns, stamped
            asm.comm_read(COMM_VDG, VID_HCNT, "r13")
            idle = asm.label("turns")
            for line in ("mv_s #256,r14", f"{idle}:", "sub #1,r14", f"bra ne,{idle},nop"):
                asm(line)
            asm.comm_read(COMM_VDG, VID_HCNT, "r10")
            pos = asm.label("pos")
            for line in ("sub r13,r10", f"bra ge,{pos},nop", "add #3432,r10", f"{pos}:",
                         "st_s r10,(r16)", "add #4,r16"):
                asm(line)
        if part == "stride":
            for name, p, q in (("near", 0x40600000, 0x40600020), ("far", 0x40610000, 0x40710000)):
                _in_sdram(q + SDROW_MISSES * 64)
                timed(f"b2b{name}", (f"mv_s #${p:08X},r19", f"mv_s #${q:08X},r20"),
                      ["ld_s (r19),r21", "ld_s (r20),r22", "add #64,r19", "add #64,r20"])
        for i, d in enumerate(SDROW_APART if part == "apart" else ()):
            p = 0x40620000 + i * 0x2000
            _in_sdram(p + d + 0x400 + SDROW_MISSES * 32)
            timed(f"ap{d:x}", (f"mv_s #${p:08X},r19", f"mv_s #${p + d + 0x400:08X},r20"),
                  ["ld_s (r19),r21", "add #32,r19", "ld_s (r20),r22", "add #32,r20"])
        asm.comm_write(COMM_VDG, VID_CTRL, "r23")
        copy = asm.label("copy")
        n = len(sdrow_value_names(part))
        for line in (f"mv_s #${MISSGAP_VALS:08X},r15", "mv_s #RESULTS,r1", f"mv_s #{n},r14",
                     f"{copy}:", "ld_s (r15),r13", "nop", "st_s r13,(r1)", "add #4,r15",
                     "add #4,r1", "sub #1,r14", f"bra ne,{copy},nop"):
            asm(line)
    return body


def _ways_forms():
    """Loads from n lines one way-size (2 KB) apart, round and round: they
    all fall in one set of MPE 0's three-way data cache."""
    return [Form(f"ways_{n}", ["ld_s ({m}),{b}", "add #$800,{m}"], repeat=n, loops=256,
                 mpes=(0,), base=0x40400000, per_loop=("mv_s r18,{m}",))
            for n in (1, 2, 3, 4, 5, 6, 8)]


# Disc 1.13: misses that differ only in how far apart the lines are. Four
# lines a multiple of the way size apart share a set, so going round them
# every load misses; the distance moves them across SDRAM rows and banks.
ROW_DISTANCES_K = (2, 4, 8, 16, 32, 64, 256, 1024)


def row_forms():
    return [Form(f"rowmiss_{bus}_{k}k", ["ld_s ({m}),{b}", f"add #${k * 1024:X},{{m}}"],
                 repeat=4, loops=256, mpes=(0,), base=base, per_loop=("mv_s r18,{m}",))
            for bus, base in (("main", 0x40400000), ("system", 0x80400000))
            for k in ROW_DISTANCES_K]


# MPE 0's instruction cache is 8 KB, direct-mapped. If it keeps its lines in
# instruction RAM, as the data cache does in data RAM, a line at address A
# goes to $20300000 + (A & $1FFF). The code it runs from SDRAM is placed so
# it lands in the top 2 KB, above the test itself.
ICACHE_BLOCK_NOPS = 512
ICACHE_SLOT = 0x1800
ICACHE_TOP = 0x20300000 + ICACHE_SLOT


def icache_value_names():
    return ([f"s{i}_{f}" for i in range(8) for f in TIMING_FIELDS]
            + ["iram_before", "iram_after", "code_at"])


def _icache_test(entry):
    """Copy a block of nops ending in rts to two places 8 KB apart in the
    runner's buffer, then time a call into the first, into the second
    (whose lines the first has just replaced), into the second again, and
    nothing. The word at the top of instruction RAM before and after says
    whether the cache lives there."""
    blk = f"{entry}_blk"

    def body(asm):
        skip = asm.label("small")
        for line in (f"mv_s #${DUMP_PARAMS + 4:08X},r1", "ld_s (r1),r14", "nop",
                     "cmp #$40000,r14", f"bra lt,{skip},nop",
                     f"mv_s #${DUMP_PARAMS:08X},r1", "ld_s (r1),r18", "nop",
                     "add #$22000,r18", "mv_s #$FFFFE000,r2", "and r2,r18",
                     f"add #${ICACHE_SLOT:X},r18", "mv_s r18,r19", "add #$2000,r19"):
            asm(line)
        asm.store("r18", 34)
        nbytes = 2 * ICACHE_BLOCK_NOPS + 256
        for dst in ("r18", "r19"):
            copy = asm.label("copy")
            for line in (f"mv_s #${POLICY_WRITE_CMD:08X},r16", f"mv_s #${64 << 16:08X},r13",
                         "st_s r13,(r16)", f"mv_s {dst},r20",
                         f"mv_s #$20300000+({blk}-{entry}),r21",
                         f"mv_s #{nbytes // 256},r22",
                         f"{copy}:",
                         f"mv_s #${POLICY_WRITE_CMD + 4:08X},r16", "st_s r20,(r16)",
                         f"mv_s #${POLICY_WRITE_CMD + 8:08X},r16", "st_s r21,(r16)"):
                asm(line)
            _dma_wait(asm, "mdmactl")
            asm(f"mv_s #${POLICY_WRITE_CMD:08X},r17")
            asm("st_s r17,mdmacptr")
            act = asm.label("act")
            for line in (f"{act}:", "ld_s mdmactl,r13", "nop", "and #$F,r13", f"bra ne,{act},nop",
                         "add #256,r20", "add #256,r21", "sub #1,r22", f"bra ne,{copy},nop"):
                asm(line)
        for line in (f"mv_s #${ICACHE_TOP:08X},r15", "ld_s (r15),r24", "nop"):
            asm(line)
        for i, target in enumerate(("r18", "r19", "r19", None)):
            asm.short_stamp(8 * i)
            if target:
                asm(f"jsr ({target}),nop")
            asm.short_stamp(8 * i + 4)
        for line in (f"mv_s #${ICACHE_TOP:08X},r15", "ld_s (r15),r25", "nop"):
            asm(line)
        asm.store("r24", 32)
        asm.store("r25", 33)
        asm(f"{skip}:")
    tail = [f"{blk}:"] + ["nop"] * ICACHE_BLOCK_NOPS + ["rts nop"] + ["nop"] * 8
    return test_block(entry, body, tail)


# Disc 1.10: MPE 0's data cache tags, read after every access. Run 10's dump
# of the tag RAM ($20400000) held one word per line, way-major: way w, set s
# at $20400000 + w * $100 + s * 4, the line's address with bit 0 set. DMA
# writes word j of line k as $CA00kk0j: lines A-E fall in set 0, 2 KB
# apart, and (disc 1.11) F-J in set 1, $20 on. After the start and after
# each access the test records the three tags of sets 0 and 1 and
# dcachectl; at the end, the 32-byte slot of data RAM that holds each
# line's first word. An upper-case letter loads the line's first word; a
# lower-case one stores to word 4 of it, or to the word given by the digit
# after it. Cache fills land over RESULTS, so the values are kept above the
# cache until the end.
DCTAG_SEQUENCES = [
    ("ABCAD", "ABCAD" * 4),
    ("ADCDACAB", "ADCDACAB" * 3),
    # 40 accesses over five lines in a fixed shuffled order
    ("rand", "EBCDAECBDCEABDEACDBCEDABCAEBDECABDACEBDA"),
    ("store", "ABCaDBEcADbEAeCD"),
    # Disc 1.11: does a hit or fill in set 1 move the way set 0 fills next?
    ("sets", "ABCAFDGBHAFCIDJEGABFHCJ"),
    ("sets_rand", "FBGDAHCIEJBFDGAICHEJFAGB"),
    # which tag bits a store sets, by word, and a store miss followed by
    # loads
    ("dirty", "Aa0Bb7Cc0c1c2c3c4c5c6c7Dd3e2FAGH"),
]
DCTAG_CMD = 0x20101800
DCTAG_STAGE = 0x20101840
DCTAG_TABLE = 0x20101880
DCTAG_VALS = 0x20101A00
DCTAG_FIELDS = ["s0w0", "s0w1", "s0w2", "s1w0", "s1w1", "s1w2", "dcachectl"]
DCTAG_LINES = "ABCDEFGHIJ"


def dctag_steps(seq):
    """(line, word, store) for each access of a sequence."""
    steps, i = [], 0
    while i < len(seq):
        c = seq[i]
        i += 1
        word = 0 if c.isupper() else 4
        if c.islower() and i < len(seq) and seq[i].isdigit():
            word = int(seq[i])
            i += 1
        steps.append((DCTAG_LINES.index(c.upper()), word, c.islower()))
    return steps


def _dctag_line_offset(k):
    return (k % 5) * 0x800 + (k // 5) * 0x20


def dctag_value_names(seq):
    steps = ["start"] + [f"{i}{'abcdefghij'[k] if st else DCTAG_LINES[k]}{w if st else ''}"
                         for i, (k, w, st) in enumerate(dctag_steps(seq))]
    return ([f"{s}_{f}" for s in steps for f in DCTAG_FIELDS]
            + [f"slot_{c}" for c in DCTAG_LINES])


def _dctag_record(asm):
    for addr in (0x20400000, 0x20400100, 0x20400200, 0x20400004, 0x20400104, 0x20400204):
        for line in (f"mv_s #${addr:08X},r1", "ld_s (r1),r2", "nop", "st_s r2,(r16)",
                     "add #4,r16"):
            asm(line)
    for line in ("ld_s dcachectl,r2", "nop", "st_s r2,(r16)", "add #4,r16"):
        asm(line)


def _dctag_test(index, seq):
    nvalues = len(dctag_value_names(seq))
    slots = DCTAG_VALS + 4 * (nvalues - len(DCTAG_LINES))
    steps = dctag_steps(seq)

    def body(asm):
        skip = asm.label("small")
        for line in (f"mv_s #${DUMP_PARAMS + 4:08X},r1", "ld_s (r1),r14", "nop",
                     f"cmp #${0x30000 + (len(DCTAG_SEQUENCES) + 1) * 0x4000:X},r14",
                     f"bra lt,{skip},nop",
                     f"mv_s #${DUMP_PARAMS:08X},r1", "ld_s (r1),r18", "nop",
                     f"add #${0x30000 + index * 0x4000:X},r18", "mv_s #$FFFFF800,r2",
                     "and r2,r18"):
            asm(line)
        # the marked lines, written by DMA past the cache
        for k in range(len(DCTAG_LINES)):
            fill = asm.label("fill")
            for line in (f"mv_s #${DCTAG_STAGE:08X},r15", f"mv_s #${0xCA000000 | k << 8:08X},r13",
                         "mv_s #8,r14", f"{fill}:", "st_s r13,(r15)", "add #4,r15",
                         "add #1,r13", "sub #1,r14", f"bra ne,{fill},nop",
                         f"mv_s #${DCTAG_CMD:08X},r16", f"mv_s #${8 << 16:08X},r13",
                         "st_s r13,(r16)", "copy r18,r13",
                         f"add #${_dctag_line_offset(k):X},r13",
                         "add #4,r16", "st_s r13,(r16)", f"mv_s #${DCTAG_STAGE:08X},r13",
                         "add #4,r16", "st_s r13,(r16)"):
                asm(line)
            _policy_dma(asm, DCTAG_CMD)
        # the sequence, as addresses from the first line (bit 0: store)
        asm(f"mv_s #${DCTAG_TABLE:08X},r15")
        for k, word, store in steps:
            entry = _dctag_line_offset(k) + 4 * word + (1 if store else 0)
            for line in (f"mv_s #${entry:X},r13", "st_s r13,(r15)", "add #4,r15"):
                asm(line)
        # no slot found yet
        asm(f"mv_s #${slots:08X},r15")
        asm("mv_s #-1,r13")
        for _ in DCTAG_LINES:
            asm("st_s r13,(r15)")
            asm("add #4,r15")
        asm(f"mv_s #${DCTAG_VALS:08X},r16")
        _dctag_record(asm)
        step, store, done = asm.label("step"), asm.label("st"), asm.label("did")
        for line in (f"mv_s #${DCTAG_TABLE:08X},r15", f"mv_s #{len(steps)},r14",
                     "mv_s #$5A5A5A5A,r20", f"{step}:", "ld_s (r15),r13", "nop",
                     "add r18,r13", "btst #0,r13", f"bra ne,{store},nop",
                     "ld_s (r13),r21", "nop", f"bra {done},nop",
                     f"{store}:", "sub #1,r13", "st_s r20,(r13)", f"{done}:"):
            asm(line)
        _dctag_record(asm)
        for line in ("add #4,r15", "sub #1,r14", f"bra ne,{step},nop"):
            asm(line)
        # where each line's first word ($CA00kk00) sits in data RAM
        slot, nxt = asm.label("slot"), asm.label("next")
        for line in ("mv_s #$20100000,r15", "mv_s #0,r14", f"{slot}:",
                     "ld_s (r15),r13", "nop", "copy r13,r2", "lsr #24,r2", "cmp #$CA,r2",
                     f"bra ne,{nxt},nop", "copy r13,r2", "and #$FF,r2", f"bra ne,{nxt},nop",
                     "copy r13,r2", "lsr #8,r2", "and #$FF,r2", f"cmp #{len(DCTAG_LINES)},r2",
                     f"bra ge,{nxt},nop", "lsl #2,r2", f"mv_s #${slots:08X},r1",
                     "add r2,r1", "st_s r14,(r1)",
                     f"{nxt}:", "add #32,r15", "add #1,r14", "cmp #192,r14",
                     f"bra ne,{slot},nop"):
            asm(line)
        if any(st for _, _, st in steps):
            # write the dirty lines back, into the buffer
            asm("mv_s r18,r23")
            asm("sub #$20000,r23")
            _policy_evict(asm, "r23")
        copy = asm.label("copy")
        for line in (f"mv_s #${DCTAG_VALS:08X},r15", "mv_s #RESULTS,r1", f"mv_s #{nvalues},r14",
                     f"{copy}:", "ld_s (r15),r13", "nop", "st_s r13,(r1)", "add #4,r15",
                     "add #4,r1", "sub #1,r14", f"bra ne,{copy},nop"):
            asm(line)
        asm(f"{skip}:")
    return body


# Disc 1.10: how the data and instruction RAM windows decode. Each test
# loads the word at the RAM's own address (the dump parameters in data
# RAM, the test's first instruction in instruction RAM), then the word the
# same distance on by the offset. A mirror reads the same; a hole faults,
# as past the ROMs.
WINDOWS = [("dtram", 0x20100F00), ("iram", 0x20300000)]
WINDOW_OFFSETS = [0x1000, 0x2000, 0x3000, 0x4000, 0x8000, 0x10000, 0x20000, 0x40000, 0x80000,
                  0xFF000]


def _window_test(addr, offset):
    def body(asm):
        for line in (f"mv_s #${addr:08X},r1", "ld_s (r1),r24", "nop",
                     f"mv_s #${addr + offset:08X},r1", "ld_s (r1),r25", "nop"):
            asm(line)
        asm.store("r24", 0)
        asm.store("r25", 1)
    return body


# Disc 1.12: does SDRAM repeat above its 8 MB? MPE 0 loads a word it knows,
# then the word the offset above it. On the Main Bus that is a marker DMA
# has written into the runner's buffer; on the System Bus a word of the
# BIOS's code. A load where nothing is fitted may hang the player, so these
# are built only on request (ONLY=^mirror_). The System Bus stops below
# $90000000, where DMA never finished on discs 1.2 and 1.3.
MIRROR_MARKER = 0xD1A5C0DE
MIRROR_OFFSETS = {"main": [0x800000 << i for i in range(7)],      # 8 MB to 512 MB
                  "sys": [0x800000 << i for i in range(5)]}       # 8 MB to 128 MB
MIRROR_SYS_WORD = 0x80785000
MIRROR_CMD, MIRROR_STAGE = 0x20101800, 0x20101840


def _mirror_test(bus, offset):
    def body(asm):
        if bus == "main":
            for line in (f"mv_s #${DUMP_PARAMS:08X},r1", "ld_s (r1),r18", "nop",
                         "add #$60000,r18", f"mv_s #${MIRROR_STAGE:08X},r15",
                         f"mv_s #${MIRROR_MARKER:08X},r13", "st_s r13,(r15)",
                         f"mv_s #${MIRROR_CMD:08X},r16", f"mv_s #${1 << 16:08X},r13",
                         "st_s r13,(r16)", "add #4,r16", "st_s r18,(r16)", "add #4,r16",
                         f"mv_s #${MIRROR_STAGE:08X},r13", "st_s r13,(r16)"):
                asm(line)
            _policy_dma(asm, MIRROR_CMD)
        else:
            asm(f"mv_s #${MIRROR_SYS_WORD:08X},r18")
        for line in ("ld_s (r18),r24", "nop", "mv_s r18,r19", f"add #${offset:X},r19",
                     "ld_s (r19),r25", "nop"):
            asm(line)
        asm.store("r18", 0)
        asm.store("r24", 1)
        asm.store("r25", 2)
    return body


def generate_t4_extra():
    """The store tests, as assembly and test definitions."""
    asm = _policy_test() + _evict_test() + _icache_test("_t4_icache")
    dctag_tests = []
    for i, (name, seq) in enumerate(DCTAG_SEQUENCES):
        entry = f"_t4_dctag_{name}"
        asm += test_block(entry, _dctag_test(i, seq))
        dctag_tests.append({"id": 0x430 + i, "name": f"dctag_{name}_mpe0", "group": 4,
                            "mpe": 0, "entry": entry, "kind": "functional", "risk": 4,
                            "values": dctag_value_names(seq), "params": {"sequence": seq}})
    window_tests = []
    for w, (region, addr) in enumerate(WINDOWS):
        for o, offset in enumerate(WINDOW_OFFSETS):
            entry = f"_t4_window_{region}_{offset:X}"
            asm += test_block(entry, _window_test(addr, offset))
            for m in (0, 1, 2):
                window_tests.append({
                    "id": 0x480 + (w * len(WINDOW_OFFSETS) + o) * 4 + m,
                    "name": f"window_{region}_{offset:X}_mpe{m}", "group": 4, "mpe": m,
                    "entry": entry, "kind": "functional", "risk": 4,
                    "values": ["own", "at_offset"],
                    "params": {"address": addr, "offset": offset},
                    # a hole faults, and the runner waits this long to see it
                    "timeout_us": 200_000})
    mirror_tests = []
    for b, (bus, offsets) in enumerate(MIRROR_OFFSETS.items()):
        for o, offset in enumerate(offsets):
            entry = f"_t4_mirror_{bus}_{offset >> 20}M"
            asm += test_block(entry, _mirror_test(bus, offset))
            mirror_tests.append({
                "id": 0x500 + b * 16 + o, "name": f"mirror_{bus}_{offset >> 20}M_mpe0",
                "group": 4, "mpe": 0, "entry": entry, "kind": "functional", "risk": 9,
                "values": ["address", "own", "at_offset"],
                "params": {"bus": bus, "offset": offset}, "timeout_us": 200_000,
                "on_request": True})
    trace_tests = []
    for i, pattern in enumerate(TRACE_PATTERNS):
        entry = f"_t4_trace_{pattern}"
        asm += test_block(entry, _trace_test(pattern))
        trace_tests.append({"id": 0x420 + i, "name": f"trace_{pattern}_mpe0", "group": 4,
                            "mpe": 0, "entry": entry, "kind": "functional", "risk": 4,
                            "values": trace_value_names(pattern),
                            "params": {"pattern": pattern}})
    missgap_tests = []
    for i, kind in enumerate(MISSGAP_KINDS):
        entry = f"_t4_missgap_{kind}"
        asm += test_block(entry, _missgap_test(i, kind))
        missgap_tests.append({"id": 0x440 + i, "name": f"missgap_{kind}_mpe0", "group": 4,
                              "mpe": 0, "entry": entry, "kind": "functional", "risk": 4,
                              "values": missgap_value_names(), "params": {"second": kind}})
    for i, off in enumerate((False, True)):
        kind = "off" if off else "on"
        entry = f"_t4_vidbus_{kind}"
        asm += test_block(entry, _vidbus_test(i, off))
        missgap_tests.append({"id": 0x450 + i, "name": f"vidbus_{kind}_mpe0", "group": 4,
                              "mpe": 0, "entry": entry, "kind": "functional", "risk": 4,
                              "values": vidbus_value_names(), "params": {"display": kind}})
    for i, part in enumerate(("stride", "apart", "idle")):
        entry = f"_t4_sdrow_{part}"
        asm += test_block(entry, _sdrow_test(part))
        missgap_tests.append({"id": 0x452 + i, "name": f"sdrow_{part}_mpe0", "group": 4,
                              "mpe": 0, "entry": entry, "kind": "functional", "risk": 4,
                              "values": sdrow_value_names(part)})
    for i, part in enumerate(VIDMAP_PARTS):
        name = f"vid{part}" if part.startswith(("pair_", "stream")) else f"vidmap_{part}"
        entry = f"_t4_{name}"
        asm += test_block(entry, _vidmap_test(i, part))
        missgap_tests.append({"id": 0x460 + i, "name": f"{name}_mpe0", "group": 4,
                              "mpe": 0, "entry": entry, "kind": "functional", "risk": 4,
                              "values": vidmap_value_names(), "params": {"part": part}})
    for i, part in enumerate(VIDSWEEP_PARTS):
        entry = f"_t4_vidsweep_{part}"
        asm += test_block(entry, _vidsweep_test(i, part))
        missgap_tests.append({"id": 0x470 + i, "name": f"vidsweep_{part}_mpe0", "group": 4,
                              "mpe": 0, "entry": entry, "kind": "functional", "risk": 4,
                              "values": vidsweep_value_names(), "params": {"part": part}})
    for i, part in enumerate(VIDRUN_PARTS):
        entry = f"_t4_vidrun_{part}"
        asm += test_block(entry, _vidrun_test(i, part))
        missgap_tests.append({"id": 0x478 + i, "name": f"vidrun_{part}_mpe0", "group": 4,
                              "mpe": 0, "entry": entry, "kind": "functional", "risk": 4,
                              "values": vidrun_value_names(), "params": {"part": part}})
    asm += test_block("_t4_vidgap", _vidgap_test())
    missgap_tests.append({"id": 0x47C, "name": "vidgap_s128_mpe0", "group": 4,
                          "mpe": 0, "entry": "_t4_vidgap", "kind": "functional", "risk": 4,
                          "values": vidgap_value_names()})
    for i, part in enumerate(VIDHOLD_PARTS):
        entry = f"_t4_vidhold_{part}"
        asm += test_block(entry, _vidhold_test(i, part))
        missgap_tests.append({"id": 0x47D + i, "name": f"vidhold_{part}_mpe0", "group": 4,
                              "mpe": 0, "entry": entry, "kind": "functional", "risk": 4,
                              "values": vidhold_value_names(), "params": {"part": part}})
    for i, ks in enumerate(VIDK_PAIRS):
        name = "vidk_" + "_".join(map(str, ks))
        entry = f"_t4_{name}"
        asm += test_block(entry, _vidk_test(ks))
        missgap_tests.append({"id": 0x4E0 + i, "name": f"{name}_mpe0", "group": 4,
                              "mpe": 0, "entry": entry, "kind": "functional", "risk": 4,
                              "values": vidk_value_names(ks), "params": {"k": list(ks)}})
    tests = [{"id": 0x400, "name": "store_policy_mpe0", "group": 4, "mpe": 0,
              "entry": "_t4_store_policy", "kind": "functional", "risk": 4,
              "values": POLICY_VALUES},
             {"id": 0x410, "name": "icache_mpe0", "group": 4, "mpe": 0,
              "entry": "_t4_icache", "kind": "functional", "risk": 4,
              "values": icache_value_names()},
             *trace_tests, *missgap_tests, *dctag_tests, *window_tests, *mirror_tests,
             # after every other T4 test
             {"id": 0x7FF0, "name": "evict_mpe0", "group": 4, "mpe": 0,
              "entry": "_t4_evict", "kind": "functional", "risk": 4, "values": []}]
    return asm, tests


def _packet(asm, text):
    """Emit one packet ("a|b" shares a packet) or a multi-line snippet.
    {next} is a label just after it; {@name} is a label unique to this copy."""
    nxt = asm.label("n") if "{next}" in text else None
    if nxt:
        text = text.replace("{next}", nxt)
    labels = {}
    text = re.sub(r"\{@(\w+)\}", lambda m: labels.setdefault(m.group(1), asm.label(m.group(1))),
                  text)
    for key, reg in REGS.items():
        text = text.replace(key, reg)
    if "\n" in text:
        for line in text.split("\n"):
            asm(line.strip())
    else:
        instrs = [i.strip() for i in text.split("|")]
        if len(instrs) == 1:
            asm(instrs[0])
        else:
            asm("{")
            for i in instrs:
                asm(i)
            asm("}")
    if nxt:
        asm(f"{nxt}:")


def _regs(line):
    for key, reg in REGS.items():
        line = line.replace(key, reg)
    return line


def _timed_form(form):
    def body(asm):
        for line in _init(form.base) + list(form.setup):
            asm(_regs(line))
        asm.short_stamp(0, hold=True)
        asm(f"mv_s #{form.loops},r12")
        asm(f"{asm.entry}_body:")
        for _ in range(form.repeat):
            for packet in form.packets:
                _packet(asm, packet)
        for packet in form.per_loop:
            _packet(asm, packet)
        asm("sub #1,r12")
        asm(f"bra ne,{asm.entry}_body,nop")
        asm.short_stamp(4)
        asm.store_held(0)
        # the overhead: the same loop without the repeated packets
        asm.short_stamp(8)
        asm(f"mv_s #{form.loops},r12")
        asm(f"{asm.entry}_over:")
        for packet in form.per_loop:
            _packet(asm, packet)
        asm("sub #1,r12")
        asm(f"bra ne,{asm.entry}_over,nop")
        asm.short_stamp(12)
        if form.observe:
            # One untimed run from fresh registers: does the consumer see the
            # producer's result, or the value from before it? The word at
            # {m} is cleared first: the timed loop left the producer's value
            # there, and disc 1.2's store_load read it at every distance.
            for line in ([f"mv_s #${form.base:08X},r19", "mv_s #0,r20", "st_s r20,(r19)"]
                         + _init(form.base) + list(form.setup)):
                asm(_regs(line))
            for packet in form.packets:
                _packet(asm, packet)
            # The store starts with an mv_s. Straight after a load, the
            # load's register write and the mv_s's land on the same tick:
            # the N501 raises a regfile mem-write port conflict.
            asm("nop")
            asm("nop")
            asm.store(REGS.get(form.observe, form.observe), len(TIMING_VALUES))
        for line in form.teardown:
            asm(_regs(line))
    return body


# Disc 1.13: how long one DMA keeps mdmactl or odmactl active, to the tick.
# After starting it, every packet loads the control register, masks the
# value loaded two packets before to the active count and adds the one
# masked a packet before to a sum, so every tick is sampled; the loop's
# counter and branch ride in the same packets, so the loop costs nothing.
# The sum over several transfers, less a fixed offset from the pipeline,
# is the time the DMA was active.
DMA_TICK_SAMPLE = "addm r12,r20,r20"
DMA_TICK_REPEATS = 8
DMAVID_LENGTHS = (1, 2, 3, 4, 6, 8, 12, 16, 24, 32, 48, 64, 96, 127)
DMAVID_REPEATS = 32
DMA_TICK_LENGTHS = {"main": (1, 2, 3, 4, 6, 8, 12, 16, 24, 32, 48, 64, 96, 127),
                    "other": (1, 2, 4, 8, 16, 32, 64, 128, 255)}


def _dma_tick_test(bus, read, longs, display_off=False, repeats=DMA_TICK_REPEATS):
    ctl, ptr = ("mdmactl", "mdmacptr") if bus == "main" else ("odmactl", "odmacptr")
    flags = longs << 16 | (DMA_READ if read else 0)
    # an estimate of the time, with room to spare, in 16-tick loops
    window = (40 + 2 * longs if bus == "main" else 60 + 3 * longs) + 128
    loops = (window + 15) // 16

    def body(asm):
        if display_off:
            asm.comm_read(COMM_VDG, VID_CTRL, "r23")
            asm(f"mv_s #${~VIDBUS_OFF_MASK & 0xFFFFFFFF:08X},r24")
            asm("and r23,r24")
            asm.comm_write(COMM_VDG, VID_CTRL, "r24")
            # a couple of lines for the fetch to stop
            wait = asm.label("off")
            for line in ("mv_s #4000,r14", f"{wait}:", "sub #1,r14", f"bra ne,{wait},nop"):
                asm(line)
        if bus == "main":
            # the runner's buffer, in Main Bus SDRAM, both ways
            asm(f"mv_s #${DUMP_PARAMS:08X},r1")
            asm("ld_s (r1),r16")
            asm("nop")
        else:
            # reads from System Bus SDRAM; writes into MPE 2's data RAM, idle
            asm(f"mv_s #${0x80400000 if read else 0x21100600:08X},r16")
        for line in (f"mv_s #${DMA_CMD:08X},r17", f"mv_s #${flags:08X},r13", "st_s r13,(r17)",
                     f"mv_s #${DMA_CMD + 4:08X},r15", "st_s r16,(r15)",
                     f"mv_s #${DMA_CMD + 8:08X},r15", f"mv_s #${DMA_INTERNAL:08X},r13",
                     "st_s r13,(r15)", "mv_s #0,r20", f"mv_s #{repeats},r22"):
            asm(line)
        rep, idle, top = asm.label("rep"), asm.label("idle"), asm.label("tick")
        asm(f"{rep}:")
        _dma_wait(asm, ctl)
        for line in (f"{idle}:", f"ld_s {ctl},r13", "nop", "and #$F,r13", f"bra ne,{idle},nop",
                     "mv_s #0,r12", "mv_s #0,r13", f"st_s #{loops},rc0", f"st_s r17,{ptr}",
                     f"{top}:"):
            asm(line)
        for i in range(16):
            extra = {12: "|dec rc0", 13: f"|bra c0ne,{top}"}.get(i, "")
            _packet(asm, f"ld_s {ctl},r13|and #$F,r13,r12|{DMA_TICK_SAMPLE}{extra}")
        for line in ("sub #1,r22", f"bra ne,{rep},nop"):
            asm(line)
        _dma_wait(asm, ctl)
        if display_off:
            asm.comm_write(COMM_VDG, VID_CTRL, "r23")
        asm("mv_s #RESULTS,r1")
        asm("st_s r20,(r1)")
        asm("add #4,r1")
        asm(f"mv_s #{repeats},r13")
        asm("st_s r13,(r1)")
        asm("add #4,r1")
        asm(f"mv_s #{loops * 16},r13")
        asm("st_s r13,(r1)")
    return body


# dmaplace_*: Main Bus transfers timed one at a time as dmatick's, each
# from another place in the line: before each one a wait of 0 to 31 turns
# of a short loop, so that they do not all start at one place in the
# display's round (dmatick's sampling loop is a whole number of rounds
# long).  Each value is the transfer's active ticks (31-22), the line
# after it (21-12) and the pixel counter before it (11-0).
DMAPLACE_LENGTHS = (1, 4, 8, 16, 32, 48, 64, 127)
DMAPLACE_REPEATS = 64
# (name, pixel type, xlen, ylen)
PIXPLACE_TESTS = (("t4_8", 4, 8, 1), ("t4_32", 4, 32, 1), ("t4_64", 4, 64, 1),
                  ("t4_8x8", 4, 8, 8), ("t2_32", 2, 32, 1), ("t2_64", 2, 64, 1))
OTHERPLACE_LENGTHS = (4, 32, 128)
MPE2PLACE_LENGTHS = (4, 16, 64)


def dmaplace_value_names():
    return [f"t{i}" for i in range(DMAPLACE_REPEATS)]


def _dma_place_test(read, longs, bus="main", pixel=None):
    """A dmaplace test: a linear transfer of longs on bus, or with pixel
    (pixel type, xlen, ylen) a pixel transfer on the Main Bus."""
    ctl, ptr = ("mdmactl", "mdmacptr") if bus == "main" else ("odmactl", "odmacptr")
    if pixel:
        ptype, xlen, ylen = pixel
        flags = 8 << 16 | 3 << 14 | (DMA_READ if read else 0) | ptype << 4
        window = 160 + 8 * max(xlen * ylen, longs)
    else:
        flags = longs << 16 | (DMA_READ if read else 0)
        window = 40 + 4 * longs + 160 if bus == "main" else 60 + 6 * longs + 160
    loops = (window + 15) // 16

    def body(asm):
        if pixel:
            asm(f"mv_s #${DUMP_PARAMS + 8:08X},r1")
            asm("ld_s (r1),r16")
            asm("nop")
            cmd = [flags, None, xlen << 16, ylen << 16, DMA_INTERNAL]
        elif bus == "main":
            # the runner's buffer, in Main Bus SDRAM, both ways
            asm(f"mv_s #${DUMP_PARAMS:08X},r1")
            asm("ld_s (r1),r16")
            asm("nop")
            cmd = [flags, None, DMA_INTERNAL]
        else:
            # reads from System Bus SDRAM; writes into MPE 2's data RAM, idle
            asm(f"mv_s #${0x80400000 if read else 0x21100600:08X},r16")
            cmd = [flags, None, DMA_INTERNAL]
        asm(f"mv_s #${DMA_CMD:08X},r17")
        for i, v in enumerate(cmd):
            if i:
                asm(f"mv_s #${DMA_CMD + 4 * i:08X},r15")
            if v is None:
                asm("st_s r16,(r15)")
            else:
                asm(f"mv_s #${v:08X},r13")
                asm("st_s r13,(r17)" if i == 0 else "st_s r13,(r15)")
        for line in ("mv_s #RESULTS,r2", f"mv_s #{DMAPLACE_REPEATS},r22"):
            asm(line)
        # start on line 30 to 199 of a field, so that all the transfers
        # (about 8 lines' worth) are in the picture
        wait, field = asm.label("pic"), asm.label("field")
        asm(f"{wait}:")
        asm.comm_read(COMM_VDG, VID_VCNT, "r21")
        for line in ("copy r21,r14", "cmp #263,r14", f"bra lt,{field},nop", "sub #263,r14",
                     f"{field}:", "cmp #30,r14", f"bra lt,{wait},nop", "cmp #200,r14",
                     f"bra ge,{wait},nop"):
            asm(line)
        rep, idle, delay, top = asm.label("rep"), asm.label("idle"), asm.label("delay"), asm.label("tick")
        asm(f"{rep}:")
        _dma_wait(asm, ctl)
        for line in (f"{idle}:", f"ld_s {ctl},r13", "nop", "and #$F,r13", f"bra ne,{idle},nop",
                     "copy r22,r11", "and #31,r11", "add #1,r11",
                     f"{delay}:", "sub #1,r11", f"bra ne,{delay},nop"):
            asm(line)
        asm.comm_read(COMM_VDG, VID_HCNT, "r10")
        for line in ("mv_s #0,r20", "mv_s #0,r12", "mv_s #0,r13", f"st_s #{loops},rc0",
                     f"st_s r17,{ptr}", f"{top}:"):
            asm(line)
        for i in range(16):
            extra = {12: "|dec rc0", 13: f"|bra c0ne,{top}"}.get(i, "")
            _packet(asm, f"ld_s {ctl},r13|and #$F,r13,r12|{DMA_TICK_SAMPLE}{extra}")
        _dma_wait(asm, ctl)
        asm.comm_read(COMM_VDG, VID_VCNT, "r21")
        for line in ("asl #22,r20", "asl #12,r21", "or r21,r20", "or r10,r20",
                     "st_s r20,(r2)", "add #4,r2", "sub #1,r22", f"bra ne,{rep},nop"):
            asm(line)
    return body


# dmaline_*: where in the frame the display holds a long Main Bus read up
# more, for the hold that comes every 8 lines with a 32-bit picture: 64
# reads of 127 longs, each at a given tick of one line, from a given line
# on (the line counter, both fields), timed as dmaplace's are and kept the
# same way.
DMALINE_FIRST = tuple(range(0, 525, 64))
DMALINE_AT = (0x21F + 200, 0x21F + 1400)


def _dma_line_test(first, at, longs=127, read=True):
    flags = longs << 16 | (DMA_READ if read else 0)
    loops = (40 + 4 * longs + 160 + 15) // 16

    def body(asm):
        asm(f"mv_s #${DUMP_PARAMS:08X},r1")
        asm("ld_s (r1),r16")
        asm("nop")
        for line in (f"mv_s #${DMA_CMD:08X},r17", f"mv_s #${flags:08X},r13", "st_s r13,(r17)",
                     f"mv_s #${DMA_CMD + 4:08X},r15", "st_s r16,(r15)",
                     f"mv_s #${DMA_CMD + 8:08X},r15", f"mv_s #${DMA_INTERNAL:08X},r13",
                     "st_s r13,(r15)", "mv_s #RESULTS,r2", f"mv_s #{DMAPLACE_REPEATS},r22",
                     f"mv_s #{first},r23"):
            asm(line)
        rep, line_wait, h_wait, top = (asm.label(x) for x in ("rep", "line", "h", "tick"))
        asm(f"{rep}:")
        _dma_wait(asm, "mdmactl")
        # the line (modulo the frame's 525), then the tick
        asm(f"{line_wait}:")
        asm.comm_read(COMM_VDG, VID_VCNT, "r21")
        for line in ("cmp r23,r21", f"bra ne,{line_wait},nop", f"{h_wait}:"):
            asm(line)
        asm.comm_read(COMM_VDG, VID_HCNT, "r10")
        for line in (f"cmp #{at},r10", f"bra lt,{h_wait},nop",
                     "mv_s #0,r20", "mv_s #0,r12", "mv_s #0,r13", f"st_s #{loops},rc0",
                     "st_s r17,mdmacptr", f"{top}:"):
            asm(line)
        for i in range(16):
            extra = {12: "|dec rc0", 13: f"|bra c0ne,{top}"}.get(i, "")
            _packet(asm, f"ld_s mdmactl,r13|and #$F,r13,r12|{DMA_TICK_SAMPLE}{extra}")
        _dma_wait(asm, "mdmactl")
        skip = asm.label("wrap")
        for line in ("asl #22,r20", "copy r23,r21", "asl #12,r21", "or r21,r20", "or r10,r20",
                     "st_s r20,(r2)", "add #4,r2", "add #1,r23", "cmp #525,r23",
                     f"bra lt,{skip},nop", "mv_s #0,r23", f"{skip}:",
                     "sub #1,r22", f"bra ne,{rep},nop"):
            asm(line)
    return body


# vidctl_*: when a vidCtrl write takes effect. From line 100 of the first
# field (the line counter at 100), 32 Main Bus reads of 64 longs, each 8
# lines after the last, 1000 ticks into the window, timed as dmaplace's
# are, with the main channel
# turned off before the first; then it is turned back on and 32 more. A
# read the display holds up shows the channel fetching. VIDCTL_START is the
# line the first write waits for, either field.
VIDCTL_START = (100, 363)
VIDCTL_STEP = 8


def vidctl_value_names():
    return [f"off{i}" for i in range(32)] + [f"on{i}" for i in range(32)]


def _vidctl_test(start, longs=64, readback=False, shift=0):
    flags = longs << 16 | DMA_READ
    loops = (40 + 4 * longs + 160 + 15) // 16

    def body(asm):
        asm(f"mv_s #${DUMP_PARAMS:08X},r1")
        asm("ld_s (r1),r16")
        asm("nop")
        for line in (f"mv_s #${DMA_CMD:08X},r17", f"mv_s #${flags:08X},r13", "st_s r13,(r17)",
                     f"mv_s #${DMA_CMD + 4:08X},r15", "st_s r16,(r15)",
                     f"mv_s #${DMA_CMD + 8:08X},r15", f"mv_s #${DMA_INTERNAL:08X},r13",
                     "st_s r13,(r15)", "mv_s #RESULTS,r2"):
            asm(line)
        first = asm.label("first")
        asm(f"{first}:")
        asm.comm_read(COMM_VDG, VID_VCNT, "r21")
        for line in (f"cmp #{start},r21", f"bra ne,{first},nop"):
            asm(line)
        asm.comm_read(COMM_VDG, VID_CTRL, "r25")
        asm(f"mv_s #${~VIDBUS_OFF_MASK & 0xFFFFFFFF:08X},r24")
        asm("and r25,r24")
        for half in ("off", "on"):
            asm.comm_write(COMM_VDG, VID_CTRL, "r24" if half == "off" else "r25")
            asm("mv_s #32,r22")
            rep, lines, same, top = (asm.label(x) for x in ("rep", "lines", "same", "tick"))
            asm(f"{rep}:")
            _dma_wait(asm, "mdmactl")
            # VIDCTL_STEP changes of the line counter
            asm(f"mv_s #{VIDCTL_STEP},r23")
            asm.comm_read(COMM_VDG, VID_VCNT, "r26")
            asm(f"{lines}:")
            asm(f"{same}:")
            asm.comm_read(COMM_VDG, VID_VCNT, "r21")
            for line in ("cmp r26,r21", f"bra eq,{same},nop", "copy r21,r26", "sub #1,r23",
                         f"bra ne,{lines},nop"):
                asm(line)
            # and then a place in the picture
            mid = asm.label("mid")
            asm(f"{mid}:")
            asm.comm_read(COMM_VDG, VID_HCNT, "r10")
            for line in (f"cmp #{0x21F + 1000},r10", f"bra lt,{mid},nop",
                         "mv_s #0,r20", "mv_s #0,r12", "mv_s #0,r13", f"st_s #{loops},rc0",
                         "st_s r17,mdmacptr", f"{top}:"):
                asm(line)
            for i in range(16):
                extra = {12: "|dec rc0", 13: f"|bra c0ne,{top}"}.get(i, "")
                _packet(asm, f"ld_s mdmactl,r13|and #$F,r13,r12|{DMA_TICK_SAMPLE}{extra}")
            _dma_wait(asm, "mdmactl")
            if readback:
                # vidCtrl as it reads now, in place of the pixel counter
                asm.comm_read(COMM_VDG, VID_CTRL, "r10")
                if shift:
                    asm(f"lsr #{shift},r10")
                asm("and #$FFF,r10")
            for line in ("asl #22,r20", "copy r26,r21", "asl #12,r21", "or r21,r20", "or r10,r20",
                         "st_s r20,(r2)", "add #4,r2", "sub #1,r22", f"bra ne,{rep},nop"):
                asm(line)
    return body


# *_vsmiss: placement tests run with MPE 0 as a partner making cache misses
# without a break, a line at a time through 64 KB, of System Bus SDRAM
# (against Other Bus transfers) or Main Bus SDRAM (against Main Bus ones),
# to see how fills from another MPE share the bus.
MISSER_BASE = {"other": 0x80600000, "main": 0x40680000}
MISSER_BYTES = 0x10000


def _misser(name, base):
    def body(asm):
        top = asm.label("top")
        for line in (f"{top}:", f"mv_s #${base:08X},r1", f"mv_s #{MISSER_BYTES // 32},r2"):
            asm(line)
        more = asm.label("more")
        for line in (f"{more}:", "ld_s (r1),r3", "add #32,r1", "sub #1,r2", f"bra ne,{more},nop",
                     f"bra {top},nop"):
            asm(line)
    return test_block(f"_t5_misser_{name}", body, done=False)


# pixel DMA timed as dmatick times linear: (name, pixel type, xlen, ylen,
# vertical, direct) into a 64-wide map in the runner's pixel buffer
PIX_TICK_TESTS = (
    [(f"t4_{n}", 4, n, 1, False, False) for n in (1, 2, 4, 8, 16, 32, 64)]
    + [("t4_8x8", 4, 8, 8, False, False), ("t4_v1x8", 4, 1, 8, True, False),
       ("t4_v8x8", 4, 8, 8, True, False)]
    + [(f"t2_{n}", 2, n, 1, False, False) for n in (2, 8, 32, 64)]
    + [("t2_8x8", 2, 8, 8, False, False), ("t2_16x8", 2, 16, 8, False, False)]
    + [(f"t3_{n}", 3, n, 1, False, False) for n in (4, 16, 64)]
    + [(f"t5_{n}", 5, n, 1, False, False) for n in (8, 32)]
    + [(f"t6_{n}", 6, n, 1, False, False) for n in (8, 32)]
    + [(f"t8_{n}", 8, n, 1, False, False) for n in (8, 32)]
    + [("t4_direct_64", 4, 64, 1, False, True), ("t2_direct_64", 2, 64, 1, False, True)])
PIX_TICK_BITS = {2: 16, 3: 8, 4: 32, 5: 32, 6: 64, 8: 32}


def _pix_tick_test(ptype, xlen, ylen, vertical, direct, read):
    flags = (8 << 16 | 3 << 14 | (DMA_READ if read else 0) | (1 << 27 if direct else 0)
             | (1 << 8 if vertical else 0) | ptype << 4)
    longs = (xlen * ylen * PIX_TICK_BITS[ptype] + 31) // 32
    window = 128 + 8 * max(xlen * ylen, longs)
    loops = (window + 15) // 16

    def body(asm):
        asm(f"mv_s #${DUMP_PARAMS + 8:08X},r1")
        asm("ld_s (r1),r16")
        asm("nop")
        for line in (f"mv_s #${DMA_CMD:08X},r17", f"mv_s #${flags:08X},r13", "st_s r13,(r17)",
                     f"mv_s #${DMA_CMD + 4:08X},r15", "st_s r16,(r15)",
                     f"mv_s #${DMA_CMD + 8:08X},r15", f"mv_s #${xlen << 16:08X},r13",
                     "st_s r13,(r15)",
                     f"mv_s #${DMA_CMD + 12:08X},r15", f"mv_s #${ylen << 16:08X},r13",
                     "st_s r13,(r15)",
                     f"mv_s #${DMA_CMD + 16:08X},r15",
                     f"mv_s #${0x12345678 if direct else DMA_INTERNAL:08X},r13",
                     "st_s r13,(r15)", "mv_s #0,r20", f"mv_s #{DMA_TICK_REPEATS},r22"):
            asm(line)
        rep, idle, top = asm.label("rep"), asm.label("idle"), asm.label("tick")
        asm(f"{rep}:")
        _dma_wait(asm, "mdmactl")
        for line in (f"{idle}:", "ld_s mdmactl,r13", "nop", "and #$F,r13", f"bra ne,{idle},nop",
                     "mv_s #0,r12", "mv_s #0,r13", f"st_s #{loops},rc0", "st_s r17,mdmacptr",
                     f"{top}:"):
            asm(line)
        for i in range(16):
            extra = {12: "|dec rc0", 13: f"|bra c0ne,{top}"}.get(i, "")
            _packet(asm, f"ld_s mdmactl,r13|and #$F,r13,r12|{DMA_TICK_SAMPLE}{extra}")
        for line in ("sub #1,r22", f"bra ne,{rep},nop"):
            asm(line)
        _dma_wait(asm, "mdmactl")
        asm("mv_s #RESULTS,r1")
        asm("st_s r20,(r1)")
        asm("add #4,r1")
        asm(f"mv_s #{DMA_TICK_REPEATS},r13")
        asm("st_s r13,(r1)")
        asm("add #4,r1")
        asm(f"mv_s #{loops * 16},r13")
        asm("st_s r13,(r1)")
    return body


# Disc 1.14: the BDU's time for a macroblock. MPE 1 (the partner) puts a
# bitstream of block data in its data RAM and starts VLD DMA channel A on
# it; MPE 2 resets the BDU, sets an intra (or non-intra) macroblock up,
# has the BDU find the stream's start code and skips its value, then has
# the BDU decode one
# macroblock (vldcmd 5), counting turns of a loop until bdumbdone (intsrc
# bit 22) and then until mcudctdone (23), with video counter stamps
# around both. Every coded block has k coefficients of run 0, level 1;
# an intra block's DC has size 0. The MCU is emptied afterwards with a
# motion predictor write into the runner's buffer.
BDU_FEED = 0x20100800      # the bitstream in MPE 1's data RAM
BDU_REGS = 0x20501200      # vldcmd; the rest follow at 16-byte steps
BDU_TESTS = [(k, 0x3F, True) for k in (0, 1, 4, 16, 63)] + [(4, 0x20, True), (16, 0x20, True),
                                                              (4, 0x3F, False), (16, 0x3F, False)]
BDU_VALUES = ["to_bdu_done", "to_dct_done", "ticks", "vldstatus", "intsrc", "data_before",
              "data_after", "debug1", "debug2", "debug3", "cc_after_cmd", "to_cf0"]
BDU_POLL_LIMIT = 50000


def bdu_bitstream(k, cbp, intra):
    """A start code (slice 1), then the block data of one macroblock
    (ISO/IEC 13818-2 tables B.12-B.14), then ones to pad, as big-endian
    longs. The start code lets the BDU find the macroblock whatever is left
    in it from before: its resets do not empty what VLD DMA has brought.
    Before it, 64 bytes of 10101010 (ends of blocks, and short DC sizes):
    a decode started before on other data, which no reset stops, runs to
    its end on them."""
    bits = "10101010" * 64 + "0" * 23 + "1" + "00000001"
    for b in range(6):
        if not cbp >> (5 - b) & 1:
            continue
        if intra:
            bits += "100" if b < 4 else "00"   # DC size 0
            bits += "110" * k                 # run 0, level 1
        elif k:
            bits += "10" + "110" * (k - 1)    # the first coefficient is "1s"
        bits += "10"                          # end of block
    bits += "1" * ((-len(bits)) % 32) + "1" * 64
    return [int(bits[i:i + 32], 2) for i in range(0, len(bits), 32)]


def _bdu_feed(name, k, cbp, intra):
    words = bdu_bitstream(k, cbp, intra)

    def body(asm):
        asm(f"mv_s #${BDU_FEED:08X},r15")
        for w in words:
            for line in (f"mv_s #${w:08X},r13", "st_s r13,(r15)", "add #4,r15"):
                asm(line)
        for line in ("mv_s #$20501120,r16", f"mv_s #${BDU_FEED & 0x7FFFF0:08X},r13",
                     "st_s r13,(r16)", "mv_s #$20501100,r16",
                     f"mv_s #${1 << 24 | len(words) * 4:08X},r13", "st_s r13,(r16)"):
            asm(line)
        idle = asm.label("idle")
        asm(f"{idle}:")
        asm(f"bra {idle},nop")
    return test_block(f"_t5_bdufeed_{name}", body, done=False)


def _bdu_test(k, cbp, intra):
    def reg(n):
        return BDU_REGS + 16 * n

    def body(asm):
        asm(f"mv_s #${reg(0):08X},r15")
        for cmd in (4, 3, 2, 6):
            asm(f"mv_s #{cmd},r13")
            asm("st_s r13,(r15)")
        # MPEG-2, intra_vlc_format 0, intra_dc_mult 1; quantiser_scale 1
        for n, v in ((1, 1 << 3), (2, 1 | (1 << 7 if intra else 0)), (3, cbp), (5, 2)):
            for line in (f"mv_s #${reg(n):08X},r16", f"mv_s #${v:X},r13", "st_s r13,(r16)"):
                asm(line)

        def pause(stem):
            wait = asm.label(stem)
            for line in ("mv_s #2000,r14", f"{wait}:", "sub #1,r14", f"bra ne,{wait},nop"):
                asm(line)
        # the feed starts; then the start code is looked for a bit at a time
        # in vlddata, and it and its value are skipped
        pause("fill")
        look, found = asm.label("look"), asm.label("found")
        for line in (f"mv_s #${reg(4):08X},r16", f"mv_s #${0x20501310:08X},r17",
                     "mv_s #8000,r14", f"{look}:", "ld_s (r17),r13", "nop", "lsr #4,r13",
                     "cmp #1,r13", f"bra eq,{found},nop", "mv_s #1,r13", "st_s r13,(r16)",
                     "nop", "nop", "sub #1,r14", f"bra ne,{look},nop", f"{found}:",
                     "mv_s #24,r13", "st_s r13,(r16)", "nop", "nop", "mv_s #8,r13",
                     "st_s r13,(r16)"):
            asm(line)
        pause("skip")
        asm("st_s #$00E00000,intclr")
        # what the bit shifter holds before the decode
        for line in (f"mv_s #${0x20501310:08X},r16", "ld_s (r16),r26", "nop"):
            asm(line)
        asm.comm_read(COMM_VDG, VID_HCNT, "r20")
        # cf0 (cc bit 9): set again once the BDU is done with the bit shifter
        for line in ("mv_s #0,r21", "mv_s #0,r22", "mv_s #0,r11", "mv_s #5,r13", "st_s r13,(r15)",
                     "ld_s cc,r3", "nop"):
            asm(line)
        loop, out = asm.label("waitcf0"), asm.label("outcf0")
        for line in (f"{loop}:", "add #1,r11", f"cmp #{BDU_POLL_LIMIT},r11", f"bra eq,{out},nop",
                     "ld_s cc,r13", "nop", "btst #9,r13", f"bra eq,{loop},nop", f"{out}:"):
            asm(line)
        for bit, cnt in ((22, "r21"), (23, "r22")):
            loop, out = asm.label(f"wait{bit}"), asm.label(f"out{bit}")
            for line in (f"{loop}:", f"add #1,{cnt}", f"cmp #{BDU_POLL_LIMIT},{cnt}",
                         f"bra eq,{out},nop", "ld_s intsrc,r13", "nop",
                         f"btst #{bit},r13", f"bra eq,{loop},nop", f"{out}:"):
                asm(line)
        asm.comm_read(COMM_VDG, VID_HCNT, "r23")
        pos = asm.label("pos")
        for line in ("sub r20,r23", f"bra ge,{pos},nop", "add #3432,r23", f"{pos}:",
                     f"mv_s #${0x20501300:08X},r16", "ld_s (r16),r24", "ld_s intsrc,r25", "nop",
                     "mv_s #$00E00000,r13", "and r13,r25",
                     # a load, then a nop: an mv_s straight after would
                     # meet the load's result at the register file
                     f"mv_s #${0x20501310:08X},r16", "ld_s (r16),r27", "nop",
                     f"mv_s #${0x20501330:08X},r16", "ld_s (r16),r28", "nop",
                     f"mv_s #${0x20501340:08X},r16", "ld_s (r16),r29", "nop",
                     f"mv_s #${0x20501350:08X},r16", "ld_s (r16),r30", "nop"):
            asm(line)
        # empty the MCU: the macroblock written into the runner's buffer
        flags = 1 << 16 | 2 << 14
        for line in (f"mv_s #${DUMP_PARAMS:08X},r1", "ld_s (r1),r18", "nop",
                     f"mv_s #${DMA_CMD:08X},r16"):
            asm(line)
        for i, f in enumerate((flags | 1 << 30, flags | 1 << 3 | 1 << 30, flags | 3 << 3 | 1 << 10)):
            for line in (f"mv_s #${f:08X},r13", "st_s r13,(r16)", "add #4,r16",
                         "st_s r18,(r16)", "add #4,r16", "mv_s #0,r13", "st_s r13,(r16)",
                         "add #4,r16", "st_s r13,(r16)", "add #4,r16"):
                asm(line)
        _dma_wait(asm, "mdmactl")
        for line in (f"mv_s #${DMA_CMD:08X},r16", "st_s r16,mdmacptr"):
            asm(line)
        _dma_wait(asm, "mdmactl")
        for i, r in enumerate(("r21", "r22", "r23", "r24", "r25", "r26", "r27", "r28", "r29", "r30",
                               "r3", "r11")):
            asm.store(r, i)
    return body


def generate_t5_extra():
    asm, tests, dmavid = "", [], []
    for bus in ("main", "other"):
        for read in (True, False):
            for longs in DMA_TICK_LENGTHS[bus]:
                name = f"dmatick_{bus}_{'read' if read else 'write'}_{longs}"
                entry = f"_t5_{name}"
                asm += test_block(entry, _dma_tick_test(bus, read, longs))
                tests.append({"id": 0x100 + len(tests), "name": f"{name}_mpe1", "group": 5,
                              "mpe": 1, "entry": entry, "kind": "functional", "risk": 5,
                              "values": ["active_ticks", "repeats", "window_ticks"],
                              "params": {"bus": bus, "read": read, "longs": longs}})
    # dmavid: Main Bus transfers timed as dmatick's, 32 of each, with the
    # display off and on in one run: the display's fetches hold DMA up
    for display in ("on", "off"):
        for read in (True, False):
            for longs in DMAVID_LENGTHS:
                name = f"dmavid_{display}_{'read' if read else 'write'}_{longs}"
                entry = f"_t5_{name}"
                asm += test_block(entry, _dma_tick_test("main", read, longs, display == "off", DMAVID_REPEATS))
                dmavid.append({"name": f"{name}_mpe1", "group": 5, "mpe": 1, "entry": entry,
                               "kind": "functional", "risk": 5,
                               "values": ["active_ticks", "repeats", "window_ticks"],
                               "params": {"bus": "main", "read": read, "longs": longs,
                                          "display": display}})
    for read in (True, False):
        for longs in DMAPLACE_LENGTHS:
            name = f"dmaplace_{'read' if read else 'write'}_{longs}"
            entry = f"_t5_{name}"
            asm += test_block(entry, _dma_place_test(read, longs))
            dmavid.append({"name": f"{name}_mpe1", "group": 5, "mpe": 1, "entry": entry,
                           "kind": "functional", "risk": 5, "values": dmaplace_value_names(),
                           "params": {"bus": "main", "read": read, "longs": longs}})
    for name, ptype, xlen, ylen, vertical, direct in PIX_TICK_TESTS:
        for read in ((False,) if direct else (True, False)):
            full = f"pixtick_{name}_{'read' if read else 'write'}"
            entry = f"_t5_{full}"
            asm += test_block(entry, _pix_tick_test(ptype, xlen, ylen, vertical, direct, read))
            tests.append({"id": 0x100 + len(tests), "name": f"{full}_mpe1", "group": 5,
                          "mpe": 1, "entry": entry, "kind": "functional", "risk": 5,
                          "values": ["active_ticks", "repeats", "window_ticks"],
                          "params": {"type": ptype, "xlen": xlen, "ylen": ylen,
                                     "vertical": vertical, "direct": direct, "read": read}})
    for k, cbp, intra in BDU_TESTS:
        name = f"bdu_{'intra' if intra else 'inter'}_k{k}_cbp{cbp:02x}"
        entry = f"_t5_{name}"
        asm += _bdu_feed(name, k, cbp, intra)
        asm += test_block(entry, _bdu_test(k, cbp, intra))
        tests.append({"id": 0x100 + len(tests), "name": f"{name}_mpe2", "group": 5, "mpe": 2,
                      "entry": entry, "kind": "functional", "risk": 5, "values": BDU_VALUES,
                      "params": {"k": k, "cbp": cbp, "intra": intra},
                      "partner_mpe": 1, "partner_entry": f"_t5_bdufeed_{name}"})
    # pixel DMA, the Other Bus, and MPE 2's Main Bus DMA from places in
    # the picture, as dmaplace's
    for read in (True, False):
        for name, ptype, xlen, ylen in PIXPLACE_TESTS:
            full = f"pixplace_{name}_{'read' if read else 'write'}"
            entry = f"_t5_{full}"
            longs = (xlen * ylen * PIX_TICK_BITS[ptype] + 31) // 32
            asm += test_block(entry, _dma_place_test(read, longs, pixel=(ptype, xlen, ylen)))
            dmavid.append({"name": f"{full}_mpe1", "group": 5, "mpe": 1, "entry": entry,
                           "kind": "functional", "risk": 5, "values": dmaplace_value_names(),
                           "params": {"type": ptype, "xlen": xlen, "ylen": ylen, "read": read,
                                      "longs": longs}})
        for longs in OTHERPLACE_LENGTHS:
            name = f"otherplace_{'read' if read else 'write'}_{longs}"
            entry = f"_t5_{name}"
            asm += test_block(entry, _dma_place_test(read, longs, bus="other"))
            dmavid.append({"name": f"{name}_mpe1", "group": 5, "mpe": 1, "entry": entry,
                           "kind": "functional", "risk": 5, "values": dmaplace_value_names(),
                           "params": {"bus": "other", "read": read, "longs": longs}})
        for longs in MPE2PLACE_LENGTHS:
            name = f"dmaplace_{'read' if read else 'write'}_{longs}"
            dmavid.append({"name": f"{name}_mpe2", "group": 5, "mpe": 2, "entry": f"_t5_{name}",
                           "kind": "functional", "risk": 5, "values": dmaplace_value_names(),
                           "params": {"bus": "main", "read": read, "longs": longs}})
    # the same with the runner quiet while they run, which leaves the
    # buses to the display and the runner's interrupts
    for read in (True, False):
        rw = "read" if read else "write"
        for bus, name, lengths in (("other", "otherplace", OTHERPLACE_LENGTHS),
                                   ("main", "dmaplace", MPE2PLACE_LENGTHS)):
            for longs in lengths:
                dmavid.append({"name": f"{name}_{rw}_{longs}_quiet_mpe1", "group": 5, "mpe": 1,
                               "entry": f"_t5_{name}_{rw}_{longs}", "kind": "quiet", "risk": 5,
                               "values": dmaplace_value_names(),
                               "params": {"bus": bus, "read": read, "longs": longs}})
    for at in DMALINE_AT:
        for first in DMALINE_FIRST:
            name = f"dmaline_{at - 0x21F}_{first}"
            entry = f"_t5_{name}"
            asm += test_block(entry, _dma_line_test(first, at))
            dmavid.append({"name": f"{name}_mpe1", "group": 5, "mpe": 1, "entry": entry,
                           "kind": "functional", "risk": 5, "values": dmaplace_value_names(),
                           "params": {"first": first, "at": at}})
    # and writes of 127 longs, in the second field
    for first in DMALINE_FIRST[4:8]:
        name = f"dmaline_write_{first}"
        entry = f"_t5_{name}"
        asm += test_block(entry, _dma_line_test(first, DMALINE_AT[0], read=False))
        dmavid.append({"name": f"{name}_mpe1", "group": 5, "mpe": 1, "entry": entry,
                       "kind": "functional", "risk": 5, "values": dmaplace_value_names(),
                       "params": {"first": first, "at": DMALINE_AT[0], "read": False}})
    for start in VIDCTL_START:
        name = f"vidctl_{start}"
        entry = f"_t5_{name}"
        asm += test_block(entry, _vidctl_test(start))
        dmavid.append({"name": f"{name}_mpe1", "group": 5, "mpe": 1, "entry": entry,
                       "kind": "functional", "risk": 5, "values": vidctl_value_names(),
                       "params": {"start": start}})
        name = f"vidctlrb_{start}"
        entry = f"_t5_{name}"
        asm += test_block(entry, _vidctl_test(start, readback=True))
        dmavid.append({"name": f"{name}_mpe1", "group": 5, "mpe": 1, "entry": entry,
                       "kind": "functional", "risk": 5, "values": vidctl_value_names(),
                       "params": {"start": start}})
    for bus, place, lengths in (("other", "otherplace", (4, 32, 128)), ("main", "dmaplace", (4, 32, 64))):
        asm += _misser(bus, MISSER_BASE[bus])
        for read in (True, False):
            rw = "read" if read else "write"
            for longs in lengths:
                dmavid.append({"name": f"{place}_{rw}_{longs}_vsmiss_mpe1", "group": 5, "mpe": 1,
                               "entry": f"_t5_{place}_{rw}_{longs}", "kind": "quiet", "risk": 5,
                               "values": dmaplace_value_names(),
                               "params": {"bus": bus, "read": read, "longs": longs, "vs": "misses"},
                               "partner_mpe": 0, "partner_entry": f"_t5_misser_{bus}"})
    # vidctlhi_*: the same, keeping vidCtrl's bits 15-4 (the overlay's on
    # bit is 15)
    name = "vidctlhi_100"
    asm += test_block(f"_t5_{name}", _vidctl_test(100, readback=True, shift=4))
    dmavid.append({"name": f"{name}_mpe1", "group": 5, "mpe": 1, "entry": f"_t5_{name}",
                 "kind": "functional", "risk": 5, "values": vidctl_value_names(),
                 "params": {"start": 100}})
    # after the others, so their ids stay as they were
    for t in dmavid:
        tests.append({"id": 0x100 + len(tests), **t})
    return asm, tests


def generate_forms(forms, group):
    """Assembly for every form, and one test definition per form and MPE."""
    blocks, tests = [], []
    for fi, form in enumerate(forms):
        entry = f"_t{group}_{form.name}"
        blocks.append(test_block(entry, _timed_form(form), form.tail))
        for m in form.mpes:
            partner = ({"partner_mpe": form.partner_mpe, "partner_entry": form.partner_entry}
                       if form.partner_entry else {})
            tests.append({"id": fi * 4 + m, "name": f"{form.name}_mpe{m}", "group": group,
                          "mpe": m, "entry": entry, "kind": "timing", "risk": group,
                          "values": TIMING_VALUES + (["observed"] if form.observe else []),
                          "params": {"repeat": form.repeat, "loops": form.loops,
                                     "packets": len(form.packets),
                                     **({"longs": form.longs} if form.longs else {})},
                          **partner})
    title = {2: "T2: instruction timing", 3: "T3: hazards", 4: "T4: memory and caches",
             5: "T5: DMA", 6: "T6: Communication Bus", 7: "T7: interrupts"}.get(group, f"T{group}")
    return header(title) + "".join(blocks), tests


# T6: the Communication Bus between MPEs -----------------------------------

def _comm_send(target):
    """Send v1 to target and wait until the transmit buffer is free."""
    return "\n".join([f"st_s #{target},commctl", "st_v v1,commxmit",
                      "{@t}:", "ld_s commctl,r13", "nop", "btst #15,r13", "bra ne,{@t},nop"])


def _wait_recv():
    return "\n".join(["{@r}:", "ld_s commctl,r13", "nop", "btst #31,r13", "bra eq,{@r},nop",
                      "ld_v commrecv,v2"])


def _partner_echo():
    """Echo every packet back to its sender, polling."""
    def body(asm):
        top, tx = asm.label("rx"), asm.label("tx")
        for line in (f"{top}:", "ld_s commctl,r8", "nop", "btst #31,r8", f"bra eq,{top},nop",
                     "ld_v commrecv,v1", "nop", "bits #6,>>#16,r8", "st_s r8,commctl",
                     "st_v v1,commxmit",
                     f"{tx}:", "ld_s commctl,r8", "nop", "btst #15,r8", f"bra ne,{tx},nop",
                     f"bra {top},nop"):
            asm(line)
    return test_block("_t6_echo", body, done=False)


ECHO_IRQ_HANDLER = ["_t6_echo_irq_handler:",
                    "ld_v commrecv,v1", "nop", "ld_s commctl,r8", "nop", "bits #6,>>#16,r8",
                    "st_s r8,commctl", "st_v v1,commxmit",
                    "_t6_echo_irq_tx:", "ld_s commctl,r8", "nop", "btst #15,r8",
                    "bra ne,_t6_echo_irq_tx,nop",
                    "st_s #$10,intclr", "rti rzi1", "nop", "nop"]


def _partner_echo_irq():
    """Echo from the Communication Bus receive interrupt; idle otherwise."""
    def body(asm):
        idle = asm.label("idle")
        for line in ("st_s #$20300000+(_t6_echo_irq_handler-_t6_echo_irq),intvec1",
                     "st_s #$FFFFFFFF,intclr", "st_s #$10,inten1", "st_s #4,intctl",
                     f"{idle}:", f"bra {idle},nop"):
            asm(line)
    return test_block("_t6_echo_irq", body, ECHO_IRQ_HANDLER, done=False)


def _partner_idle():
    """Never reads the bus, so its receive buffer fills."""
    def body(asm):
        idle = asm.label("idle")
        asm(f"{idle}:")
        asm(f"bra {idle},nop")
    return test_block("_t6_idle", body, done=False)


FULL_POLLS = 100000


def _full_receiver():
    """Three packets to a partner that never reads: commctl after each, and how
    long the second and third sends wait before the buffer frees or fails."""
    def body(asm):
        for i in range(3):
            wait, done = asm.label("wait"), asm.label("done")
            for line in ("st_s #2,commctl", "st_v v1,commxmit", f"mv_s #{FULL_POLLS},r9",
                         f"{wait}:", "ld_s commctl,r8", "nop", "btst #15,r8",
                         f"bra eq,{done},nop", "sub #1,r9", f"bra ne,{wait},nop",
                         f"{done}:", "ld_s commctl,r8", "nop"):
                asm(line)
            asm.store("r8", 2 * i)
            asm.store("r9", 2 * i + 1)
    return test_block("_t6_full_receiver", body)


def generate_t6():
    forms = []
    for a, b in ((0, 1), (1, 0), (0, 2), (2, 0), (1, 2), (2, 1)):
        forms.append(Form(f"roundtrip_{a}{b}", [_comm_send(b) + "\n" + _wait_recv()],
                          repeat=16, loops=64, mpes=(a,), partner_mpe=b,
                          partner_entry="_t6_echo"))
    forms.append(Form("roundtrip_irq_12", [_comm_send(2) + "\n" + _wait_recv()],
                      repeat=16, loops=64, mpes=(1,), partner_mpe=2,
                      partner_entry="_t6_echo_irq"))
    asm, tests = generate_forms(forms, 6)
    asm += _partner_echo() + _partner_echo_irq() + _partner_idle() + _full_receiver()
    tests.append({"id": 100, "name": "full_receiver_mpe1", "group": 6, "mpe": 1,
                  "entry": "_t6_full_receiver", "kind": "functional", "risk": 6,
                  "values": ["ctl1", "polls_left1", "ctl2", "polls_left2", "ctl3", "polls_left3"],
                  "partner_mpe": 2, "partner_entry": "_t6_idle"})
    return asm, tests


# T7: interrupts ---------------------------------------------------------------

SWINT_HANDLER = ["_t7_swint_handler:", "st_s #2,intclr", "ld_s cc,r16", "add #1,r15",
                 "st_s r16,cc", "rti rzi1", "nop", "nop"]


def generate_t7():
    """A software interrupt per packet: raise it, wait for the handler to count it."""
    form = Form("swint",
                ["\n".join(["mv_s r15,r14", "st_s #2,intsrc",
                            "{@w}:", "cmp r14,r15", "bra eq,{@w},nop"])],
                repeat=16, loops=256,
                setup=("mv_s #0,r15", "st_s #$20300000+(_t7_swint_handler-_t7_swint),intvec1",
                       "st_s #$FFFFFFFF,intclr", "st_s #2,inten1", "st_s #4,intctl"),
                teardown=("st_s #8,intctl", "st_s #0,inten1", "st_s #$FFFFFFFF,intclr"),
                tail=tuple(SWINT_HANDLER))
    return generate_forms([form], 7)


# T8: results and flags of ALU and MUL operations -------------------------

T8_EDGES = [(0, 0), (1, 0xFFFFFFFF), (0xFFFFFFFF, 1), (0x7FFFFFFF, 1),
            (0x80000000, 0xFFFFFFFF), (0x80000000, 0x80000000), (0x7FFFFFFF, 0x7FFFFFFF),
            (32, 5), (0xFFFFFFE0, 5), (31, 5), (0xFFFFFFE1, 5), (16, 0xFFFFFFFB)]
T8_SETS = 128
T8_SEED = 0xC0FFEE00

# (name, packet, result register, cc before). a is in r20 and b in r21
# before each, and cc is set to the last field, so no flag is left over from
# the set before (disc 1.0 let them carry, and could not tell an operation's
# flags from the ones it leaves alone). The _cz and _cc variants start with
# flags set, to see carry in, sticky Z, and which flags an operation keeps.
CC_Z, CC_C, CC_LOW5 = 0x1, 0x2, 0x1F
T8_OPS = [("add", "add r20,r21", "r21", 0), ("sub", "sub r20,r21", "r21", 0),
          ("and", "and r20,r21", "r21", 0), ("or", "or r20,r21", "r21", 0),
          ("eor", "eor r20,r21", "r21", 0), ("cmp", "cmp r20,r21", "r21", 0),
          ("addwc", "addwc r20,r21", "r21", 0), ("subwc", "subwc r20,r21", "r21", 0),
          ("as", "as r20,r21", "r21", 0), ("ls", "ls r20,r21", "r21", 0),
          ("rot", "rot r20,r21", "r21", 0), ("msb", "msb r20,r21", "r21", 0),
          ("abs", "abs r21", "r21", 0), ("neg", "neg r21", "r21", 0),
          ("mul16", "mul r20,r21,>>#16,r21", "r21", 0),
          ("mul0", "mul r20,r21,>>#0,r21", "r21", 0),
          ("addm", "addm r20,r21,r22", "r22", 0), ("subm", "subm r20,r21,r22", "r22", 0),
          ("butt", "butt r20,r21,r22", "r22", 0),
          ("addwc_cz", "addwc r20,r21", "r21", CC_C | CC_Z),
          ("subwc_cz", "subwc r20,r21", "r21", CC_C | CC_Z),
          ("mul16_cc", "mul r20,r21,>>#16,r21", "r21", CC_LOW5),
          ("addm_cc", "addm r20,r21,r22", "r22", CC_LOW5),
          ("butt_cc", "butt r20,r21,r22", "r22", CC_LOW5),
          ("msb_cc", "msb r20,r21", "r21", CC_LOW5),
          # disc 1.5
          ("sat16", "sat #16,r21", "r21", 0), ("bits", "bits #7,>>#5,r21", "r21", 0),
          ("ftst", "ftst r20,r21", "r21", 0), ("not", "not r21", "r21", 0),
          ("asr7", "asr #7,r21", "r21", 0), ("lsr7", "lsr #7,r21", "r21", 0),
          ("asl7", "asl #7,r21", "r21", 0), ("rot7", "rot #7,r21", "r21", 0),
          ("btst7", "btst #7,r21", "r21", 0), ("add3", "add r20,r21,r22", "r22", 0),
          ("sub3", "sub r20,r21,r22", "r22", 0),
          ("mul8", "mul r20,r21,>>#8,r21", "r21", 0),
          ("mul24", "mul r20,r21,>>#24,r21", "r21", 0),
          ("mul30", "mul r20,r21,>>#30,r21", "r21", 0)]


def _xorshift(x):
    x ^= (x << 13) & 0xFFFFFFFF
    x ^= x >> 17
    x ^= (x << 5) & 0xFFFFFFFF
    return x


def t8_operands(op_index):
    """The (a, b) pairs a T8 test uses, in order: the edge cases, then pairs
    from xorshift32 seeded with T8_SEED + op_index."""
    pairs = list(T8_EDGES)
    x = T8_SEED + op_index
    while len(pairs) < T8_SETS:
        x = _xorshift(x)
        a = x
        x = _xorshift(x)
        pairs.append((a, x))
    return pairs


def t8_checksum(values):
    h = 0
    for v in values:
        h = ((h * 33) & 0xFFFFFFFF) ^ v
    return h


def t8_value_names():
    return (["hash_results", "hash_flags"] + [f"result{i}" for i in range(T8_SETS)]
            + [f"flags{i}" for i in range(T8_SETS)] + ["cc_at_start"])


def _t8_test(op_index, packet, result, cc):
    def body(asm):
        def one_set():
            for line in (f"st_s #{cc},cc", "nop", "nop",
                         packet, "nop", "nop", "nop", "ld_s cc,r23", "nop",
                         f"st_s {result},(r19)", "add #4,r19", "st_s r23,(r18)", "add #4,r18",
                         "copy r26,r27", "lsl #5,r27", "add r27,r26", f"eor {result},r26",
                         "copy r28,r27", "lsl #5,r27", "add r27,r28", "eor r23,r28"):
                asm(line)

        # what the test found in cc, left by whatever ran before it
        asm("ld_s cc,r23")
        asm("nop")
        asm("nop")
        asm.store("r23", 2 + 2 * T8_SETS)
        for line in ("mv_s #0,r26", "mv_s #0,r28", "mv_s #RESULTS+8,r19",
                     f"mv_s #RESULTS+{8 + 4 * T8_SETS},r18",
                     f"mv_s #${T8_SEED + op_index:08X},r24"):
            asm(line)
        for a, b in T8_EDGES:
            asm(f"mv_s #${a:08X},r20")
            asm(f"mv_s #${b:08X},r21")
            one_set()
        top = asm.label("set")
        asm(f"mv_s #{T8_SETS - len(T8_EDGES)},r13")
        asm(f"{top}:")
        for dst in ("r20", "r21"):
            for line in ("copy r24,r25", "lsl #13,r25", "eor r25,r24",
                         "copy r24,r25", "lsr #17,r25", "eor r25,r24",
                         "copy r24,r25", "lsl #5,r25", "eor r25,r24", f"copy r24,{dst}"):
                asm(line)
        one_set()
        asm("sub #1,r13")
        asm(f"bra ne,{top},nop")
        asm.store("r26", 0)
        asm.store("r28", 1)
    return body


# Disc 1.5: vector and pixel operations. a is v2 (r8-r11), b is v3
# (r12-r15), both from xorshift32 seeded with T8V_SEED + the op's index; a
# scalar result goes to r20. Each set's four result words are stored, then
# the flags. There is no host reference yet: Nuance's run is the comparison.
T8V_SETS = 32
T8V_SEED = 0x5EC70000
T8V_OPS = [("add_sv", "add_sv v2,v3", "v3"), ("sub_sv", "sub_sv v2,v3", "v3"),
           ("add_p", "add_p v2,v3", "v3"), ("sub_p", "sub_p v2,v3", "v3"),
           ("mul_sv16", "mul_sv v2,v3,>>#16,v3", "v3"),
           ("mul_sv_r16", "mul_sv r8,v3,>>#16,v3", "v3"),
           ("mul_p16", "mul_p v2,v3,>>#16,v3", "v3"),
           ("mul_p_r16", "mul_p r8,v3,>>#16,v3", "v3"),
           ("mul_p14", "mul_p v2,v3,>>#14,v3", "v3"),
           ("dotp16", "dotp v2,v3,>>#16,r20", "r20"),
           ("dotp30", "dotp v2,v3,>>#30,r20", "r20")]


def t8v_value_names():
    return (["cc_at_start", "pad1", "pad2", "pad3"]
            + [f"r{i}_{k}" for i in range(T8V_SETS) for k in range(4)]
            + [f"flags{i}" for i in range(T8V_SETS)])


def _xorshift_into(asm, dsts, seed="r0", tmp="r2"):
    for dst in dsts:
        for line in (f"copy {seed},{tmp}", f"lsl #13,{tmp}", f"eor {tmp},{seed}",
                     f"copy {seed},{tmp}", f"lsr #17,{tmp}", f"eor {tmp},{seed}",
                     f"copy {seed},{tmp}", f"lsl #5,{tmp}", f"eor {tmp},{seed}",
                     f"copy {seed},{dst}"):
            asm(line)


def _t8v_test(op_index, packet, result):
    def body(asm):
        asm("ld_s cc,r23")
        asm("nop")
        asm("nop")
        asm.store("r23", 0)
        for line in (f"mv_s #${T8V_SEED + op_index:08X},r0", "mv_s #RESULTS+16,r17",
                     f"mv_s #RESULTS+{16 + 16 * T8V_SETS},r16", f"mv_s #{T8V_SETS},r22"):
            asm(line)
        top = asm.label("set")
        asm(f"{top}:")
        _xorshift_into(asm, [f"r{n}" for n in range(8, 16)])
        for line in ("st_s #0,cc", "nop", "nop", packet, "nop", "nop", "nop",
                     "ld_s cc,r23", "nop",
                     "st_v v3,(r17)" if result == "v3" else f"st_s {result},(r17)",
                     "add #16,r17", "st_s r23,(r16)", "add #4,r16", "sub #1,r22",
                     f"bra ne,{top},nop"):
            asm(line)
    return body


# (name, linpixctl, ld_pz too, st_p and st_pz too). Only the 32- and 64-bit
# types can be stored (the manual); types 5 and 6 carry Z.
PIXEL_TYPES = [("type2", 2 << 20, False, False), ("type2_chnorm", 1 << 28 | 2 << 20, False, False),
               ("type4", 4 << 20, False, True), ("type5", 5 << 20, True, True),
               ("type6", 6 << 20, True, True),
               # disc 1.6
               ("type4_z", 4 << 20, True, True), ("type4_chnorm", 1 << 28 | 4 << 20, True, True),
               ("type6_chnorm", 1 << 28 | 6 << 20, True, True),
               ("type1", 1 << 20, False, False), ("type3", 3 << 20, False, False)]
PIXEL_CLUTBASE = 0x20100C00  # set for every pixel test; the CLUT types use it
PIXEL_SETS = 16
PIXEL_SEED = 0x91C5E100
PIXEL_LOAD, PIXEL_STORE = SCRATCH, SCRATCH + 0x100


def pixel_value_names(z, store):
    kinds = ["ld_p"] + (["ld_pz"] if z else []) + (["st_p"] if store else []) \
        + (["st_pz"] if store and z else [])
    return (["linpixctl", "pad1", "pad2", "pad3"]
            + [f"{k}{i}_{w}" for i in range(PIXEL_SETS) for k in kinds for w in range(4)])


def _pixel_test(index, linpixctl, z, store):
    """Each set: a random vector v2 and random memory words v3. Loads read
    v3's words as a pixel; stores write v2 as one into cleared memory, which
    is then read back as words."""
    def body(asm):
        for line in (f"mv_s #${PIXEL_CLUTBASE:08X},r23", "st_s r23,clutbase",
                     f"mv_s #${linpixctl:08X},r23", "st_s r23,linpixctl", "nop",
                     "ld_s linpixctl,r23", "nop", "nop"):
            asm(line)
        asm.store("r23", 0)
        for line in (f"mv_s #${PIXEL_SEED + index:08X},r0", "mv_s #RESULTS+16,r17",
                     f"mv_s #${PIXEL_LOAD:08X},r19", f"mv_s #${PIXEL_STORE:08X},r18",
                     f"mv_s #{PIXEL_SETS},r22"):
            asm(line)
        top = asm.label("set")
        asm(f"{top}:")
        _xorshift_into(asm, [f"r{n}" for n in range(8, 16)])
        asm("st_v v3,(r19)")
        loads = [("ld_p", "ld_p (r19),v1")] + ([("ld_pz", "ld_pz (r19),v1")] if z else [])
        for _, op in loads:
            for line in (op, "nop", "nop", "st_v v1,(r17)", "add #16,r17"):
                asm(line)
        if store:
            stores = [("st_p", "st_p v2,(r18)")] + ([("st_pz", "st_pz v2,(r18)")] if z else [])
            for _, op in stores:
                for line in ("mv_s #0,r4", "mv_s #0,r5", "mv_s #0,r6", "mv_s #0,r7",
                             "st_v v1,(r18)", op, "nop", "ld_v (r18),v1", "nop", "nop",
                             "st_v v1,(r17)", "add #16,r17"):
                    asm(line)
        asm("sub #1,r22")
        asm(f"bra ne,{top},nop")
    return body


# Disc 1.6: which pixel ld_p (xy) and (uv) read. Data RAM from XY_TABLE holds
# 256 words, word i = (2i) << 16 | (2i + 1), so every halfword is its own
# index and a 32-bit pixel's Y and Cr give 2i: the elements loaded say where
# from. Each config sets the control register and the base, then loads at
# each (x, y) in 16.16.
XY_TABLE = SCRATCH
T4, T2, T6 = 4 << 20, 2 << 20, 6 << 20
_PTS = [(0, 0), (1, 0), (2, 0), (15, 0), (0, 1), (1, 1), (3, 2), (15, 3),
        (0x18000, 0), (0, 0x2C000), (0xFFFF, 0), (0, 0)]
XY_CONFIGS = [
    ("w16", "xy", T4 | 16, _PTS),
    ("w8", "xy", T4 | 8, [(0, 1), (7, 1), (8, 0), (3, 3), (1, 7), (9, 2)]),
    ("w0", "xy", T4 | 0, [(3, 5), (0, 9), (7, 1)]),
    ("w4", "xy", T4 | 4, [(1, 1), (3, 2), (5, 0), (0, 7)]),
    ("mip1", "xy", T4 | 1 << 24 | 16, [(0x20000, 0), (0x10000, 0), (0x60000, 0x40000),
                                       (0x30000, 0x20000)]),
    ("mip2", "xy", T4 | 2 << 24 | 16, [(0x40000, 0), (0x20000, 0), (0xC0000, 0x80000)]),
    ("xtile12", "xy", T4 | 12 << 16 | 16, [(21, 0), (16, 1), (0x7FFF, 2)]),
    ("ytile12", "xy", T4 | 12 << 12 | 16, [(0, 17), (3, 21), (1, 0x7FFF)]),
    ("xrev", "xy", T4 | 1 << 30 | 16, [(0x8000, 0), (0x4000, 0), (0xC000, 1), (0x1000, 0)]),
    ("type2_w16", "xy", T2 | 16, [(0, 0), (1, 0), (2, 0), (5, 1), (15, 2)]),
    ("type6_w16", "xy", T6 | 16, [(0, 0), (1, 0), (1, 1), (7, 2)]),
    ("uv_w16", "uv", T4 | 16, [(0, 0), (1, 0), (3, 2), (15, 3), (0x18000, 0)]),
    # disc 1.7: the other bilinear forms, each with its own data type
    ("ld_s_w16", "xy", 0xA << 20 | 16, [(0, 0), (1, 0), (3, 2), (15, 3)], "ld_s (xy),r4"),
    ("ld_w_w16", "xy", 0x9 << 20 | 16, [(0, 0), (1, 0), (3, 2), (15, 3)], "ld_w (xy),r4"),
    ("ld_b_w16", "xy", 0x8 << 20 | 16, [(0, 0), (1, 0), (3, 2), (15, 3)], "ld_b (xy),r4"),
    ("ld_sv_w8", "xy", 0xC << 20 | 8, [(0, 0), (1, 0), (3, 2), (7, 3)], "ld_sv (xy),v1"),
    ("ld_v_w4", "xy", 0xD << 20 | 4, [(0, 0), (1, 0), (3, 2), (1, 3)], "ld_v (xy),v1"),
]


def xy_value_names(points):
    return ["ctl", "pad1", "pad2", "pad3"] + [f"p{k}_e{e}" for k in range(len(points))
                                              for e in range(3)]


def _xy_point(v):
    """An (x, y) entry: small ints are whole pixels, else already 16.16."""
    return v << 16 if v < 0x100 or v in (0x7FFF, 0x8000, 0x4000, 0xC000, 0x1000) else v


def _xy_test(mode, ctl, points, op=None):
    regs = {"xy": ("xyctl", "xybase", "rx", "ry"), "uv": ("uvctl", "uvbase", "ru", "rv")}[mode]
    op = op or f"ld_p ({mode}),v1"

    def body(asm):
        top = asm.label("fill")
        for line in (f"mv_s #${XY_TABLE:08X},r15", "mv_s #0,r13", "mv_s #256,r14", f"{top}:",
                     "copy r13,r16", "lsl #17,r16", "copy r13,r17", "lsl #1,r17", "add #1,r17",
                     "or r17,r16", "st_s r16,(r15)", "add #4,r15", "add #1,r13", "sub #1,r14",
                     f"bra ne,{top},nop",
                     f"mv_s #${ctl:08X},r16", f"st_s r16,{regs[0]}",
                     f"mv_s #${XY_TABLE:08X},r16", f"st_s r16,{regs[1]}", "nop",
                     f"ld_s {regs[0]},r23", "nop", "nop"):
            asm(line)
        asm.store("r23", 0)
        for k, (x, y) in enumerate(points):
            for line in (f"mv_s #${_xy_point(x):08X},r16", f"st_s r16,{regs[2]}",
                         f"mv_s #${_xy_point(y):08X},r17", f"st_s r17,{regs[3]}", "nop",
                         "mv_s #0,r4", "mv_s #0,r5", "mv_s #0,r6", op, "nop", "nop"):
                asm(line)
            for e in range(3):
                asm.store(f"r{4 + e}", 4 + 3 * k + e)
    return body


# Disc 1.7: the branch unit. Each condition is tried against each cc value,
# written to cc first; the test reports cc as read back and a mask of the
# conditions that branched.
BRANCH_CONDITIONS = ["ne", "c0eq", "c1eq", "cc", "eq", "cs", "vc", "vs", "lt", "mvc", "mvs",
                     "hi", "le", "ls", "pl", "mi", "gt", "t", "modmi", "modpl", "ge", "modge",
                     "modlt", "c0ne", "c1ne", "cf0lo", "cf0hi", "cf1lo", "cf1hi"]
BRANCH_CC = [0, 0x1, 0x2, 0x4, 0x8, 0x10, 0x20, 0x40, 0x80, 0x100, 0x200, 0x400,
             0x3, 0x5, 0x6, 0x9, 0xA, 0xC, 0xD, 0xE, 0xF, 0x7FF, 0x60, 0x180, 0x600,
             0x7FE, 0x123, 0x2C4, 0x51A, 0x3B7, 0x0B9, 0x6D2]
BRANCH_TABLE = SCRATCH


def branch_value_names():
    return ([f"cc_read{i}" for i in range(len(BRANCH_CC))]
            + [f"taken{i}" for i in range(len(BRANCH_CC))])


def _branch_test():
    def body(asm):
        asm(f"mv_s #${BRANCH_TABLE:08X},r15")
        for v in BRANCH_CC:
            asm(f"mv_s #${v:X},r13")
            asm("st_s r13,(r15)")
            asm("add #4,r15")
        top = asm.label("cc")
        for line in (f"mv_s #${BRANCH_TABLE:08X},r19", "mv_s #RESULTS,r17",
                     f"mv_s #RESULTS+{4 * len(BRANCH_CC)},r16", f"mv_s #{len(BRANCH_CC)},r22",
                     f"{top}:", "ld_s (r19),r21", "nop", "mv_s #0,r20",
                     "st_s r21,cc", "nop", "nop", "ld_s cc,r23", "nop", "st_s r23,(r17)"):
            asm(line)
        for k, cond in enumerate(BRANCH_CONDITIONS):
            taken, after = asm.label("tk"), asm.label("nt")
            for line in ("st_s r21,cc", "nop", "nop", f"bra {cond},{taken},nop",
                         f"bra {after},nop", f"{taken}:", f"or #${1 << k:X},r20", f"{after}:"):
                asm(line)
        for line in ("st_s r20,(r16)", "add #4,r19", "add #4,r17", "add #4,r16",
                     "sub #1,r22", f"bra ne,{top},nop"):
            asm(line)
    return body


# The loop counters: each start value is written, then counted down three
# times with dec, reading the counter and cc after each.
COUNTER_STARTS = [0, 1, 2, 3, 0xFFFF, 0x10000, 0x12345678]


def counter_value_names():
    return [f"{c}_{i}_{what}" for c in ("rc0", "rc1") for i in range(len(COUNTER_STARTS))
            for what in ("read", "dec1", "cc1", "dec2", "cc2", "dec3", "cc3")]


def _counter_test():
    def body(asm):
        n = 0
        for c in ("rc0", "rc1"):
            for v in COUNTER_STARTS:
                for line in ("st_s #0,cc", f"mv_s #${v:X},r20", f"st_s r20,{c}", "nop",
                             f"ld_s {c},r21", "nop", "nop"):
                    asm(line)
                asm.store("r21", n)
                n += 1
                for _ in range(3):
                    for line in (f"dec {c}", "nop", f"ld_s {c},r21", "nop", "ld_s cc,r22", "nop",
                                 "nop"):
                        asm(line)
                    asm.store("r21", n)
                    asm.store("r22", n + 1)
                    n += 2
    return body


# modulo and range on each index register against its range, and addr.
INDEX_RANGE = {"rx": ("xyrange", 10 << 16 | 7), "ry": ("xyrange", 10 << 16 | 7),
               "ru": ("uvrange", 5 << 16 | 3), "rv": ("uvrange", 5 << 16 | 3)}
INDEX_VALUES = [-12, -10, -3, -1, 0, 3, 6, 7, 9, 10, 11, 19, 20, 25]
ADDR_OPS = [("rx", "addr #1,rx", 0), ("rx", "addr #-1,rx", 0), ("ry", "addr r20,ry", 0x30000),
            ("ru", "addr #$8000,ru", 0x10000), ("rv", "addr r20,rv", -0x18000)]


def index_value_names(regs, addr):
    names = [f"{reg}_{i}_{w}" for reg in regs for i in range(len(INDEX_VALUES))
             for w in ("modulo", "cc_modulo", "cc_range")]
    return names + ([f"addr{i}" for i in range(len(ADDR_OPS))] if addr else [])


def _index_test(regs, addr):
    """Two tests, as one is too big for MPE 1's instruction RAM."""
    def body(asm):
        for rng, value in sorted({INDEX_RANGE[r] for r in regs}):
            asm(f"mv_s #${value:08X},r20")
            asm(f"st_s r20,{rng}")
        n = 0
        for reg in regs:
            for v in INDEX_VALUES:
                fixed = (v << 16) & 0xFFFFFFFF
                for line in ("st_s #0,cc", f"mv_s #${fixed:08X},r20", f"st_s r20,{reg}", "nop",
                             f"modulo {reg}", "nop", f"ld_s {reg},r21", "nop", "ld_s cc,r22",
                             "nop", "nop"):
                    asm(line)
                asm.store("r21", n)
                asm.store("r22", n + 1)
                for line in ("st_s #0,cc", f"st_s r20,{reg}", "nop", f"range {reg}", "nop",
                             "ld_s cc,r22", "nop", "nop"):
                    asm(line)
                asm.store("r22", n + 2)
                n += 3
        for reg, op, r20 in (ADDR_OPS if addr else ()):
            for line in (f"mv_s #${0x20000:08X},r21", f"st_s r21,{reg}",
                         f"mv_s #${r20 & 0xFFFFFFFF:08X},r20", "nop", op, "nop",
                         f"ld_s {reg},r21", "nop", "nop"):
                asm(line)
            asm.store("r21", n)
            n += 1
    return body


def generate_t8():
    blocks, tests = [], []
    for i, (name, packet, result, cc) in enumerate(T8_OPS):
        entry = f"_t8_{name}"
        blocks.append(test_block(entry, _t8_test(i, packet, result, cc)))
        tests.append({"id": i, "name": f"t8_{name}", "group": 8, "mpe": 1, "entry": entry,
                      "kind": "functional", "risk": 8, "values": t8_value_names(),
                      "params": {"op_index": i, "cc": cc}})
    for i, (name, packet, result) in enumerate(T8V_OPS):
        entry = f"_t8v_{name}"
        blocks.append(test_block(entry, _t8v_test(i, packet, result)))
        tests.append({"id": 100 + i, "name": f"t8v_{name}", "group": 8, "mpe": 1,
                      "entry": entry, "kind": "functional", "risk": 8,
                      "values": t8v_value_names(), "params": {"op_index": i}})
    for i, (name, linpixctl, z, store) in enumerate(PIXEL_TYPES):
        entry = f"_t8p_{name}"
        blocks.append(test_block(entry, _pixel_test(i, linpixctl, z, store)))
        tests.append({"id": 200 + i, "name": f"t8p_{name}", "group": 8, "mpe": 1,
                      "entry": entry, "kind": "functional", "risk": 8,
                      "values": pixel_value_names(z, store),
                      "params": {"linpixctl": linpixctl}})
    for name, idx, gen, values in (("branch_conditions", 400, _branch_test, branch_value_names()),
                                   ("counters", 401, _counter_test, counter_value_names()),
                                   ("index_xy", 402, lambda: _index_test(("rx", "ry"), False),
                                    index_value_names(("rx", "ry"), False)),
                                   ("index_uv", 403, lambda: _index_test(("ru", "rv"), True),
                                    index_value_names(("ru", "rv"), True))):
        entry = f"_t8u_{name}"
        blocks.append(test_block(entry, gen()))
        tests.append({"id": idx, "name": f"t8u_{name}", "group": 8, "mpe": 1, "entry": entry,
                      "kind": "functional", "risk": 8, "values": values})
    for i, (name, mode, ctl, points, *op) in enumerate(XY_CONFIGS):
        entry = f"_t8xy_{name}"
        blocks.append(test_block(entry, _xy_test(mode, ctl, points, *op)))
        tests.append({"id": 300 + i, "name": f"t8xy_{name}", "group": 8, "mpe": 1,
                      "entry": entry, "kind": "functional", "risk": 8,
                      "values": xy_value_names(points),
                      "params": {"ctl": ctl, "mode": mode,
                                 "points": [[_xy_point(x), _xy_point(y)] for x, y in points]}})
    return header("T8: results and flags") + "".join(blocks), tests


# T9: dumps ------------------------------------------------------------------

DUMP_CHUNK_BYTES = 256
DUMP_PARAMS = 0x20100F00  # the runner leaves {buffer, size, pixel buffer} here
DUMP_STAGE = 0x20100400
DUMP_READ_CMD, DUMP_WRITE_CMD = 0x20100300, 0x20100340

# (name, base, bytes, how it is read, MPEs). "ld" loads word by word;
# "dma_main"/"dma_other" read with linear DMA on that bus; "dma_local" writes
# straight from the MPE's own memory to the buffer, local memory being the
# internal end of the DMA. Disc 1.2 found ld faults in the instruction ROM.
DUMP_REGIONS = [
    ("irom_ld", 0x20200000, 0x10000, "ld", (0, 1, 2)),
    ("dtrom_ld", 0x20000000, 0x10000, "ld", (0, 1, 2)),
    ("dtags_ld", 0x20400000, 0x2000, "ld", (0,)),
    ("itags_ld", 0x20480000, 0x2000, "ld", (0,)),
    # Control registers, skipping commxmit/commrecv: reading commrecv's last
    # word clears the receive flag. Disc 1.2 read MPE 1's.
    ("ctlreg_lo", 0x20500000, 0x800, "ld", (0, 1, 2)),
    ("ctlreg_hi", 0x20500900, 0x700, "ld", (0, 1, 2)),
    # These three DMAs never finished on discs 1.2 and 1.3, and left MPE 1's
    # DMA stuck until the player was switched off. Disc 1.4 runs on a player
    # that has to stay up for the debugger, so they run on no MPE; their
    # entries stay, to keep the other dumps' ids.
    ("irom_dma_mpe2", 0x21200000, 0x10000, "dma_main", ()),
    ("flash", 0xF0000000, 0x10000, "dma_other", ()),
    ("sram0", 0x90000000, 0x10000, "dma_other", ()),
    # The data ROM again, the other way: if it matches dtrom_ld, dma_local
    # reads local memory faithfully.
    ("dtrom_dma", 0x20000000, 0x4000, "dma_local", (0,)),
    ("irom_dma", 0x20200000, 0x10000, "dma_local", (0, 1, 2)),
]


def _dma_wait(asm, ctl):
    pend, act = asm.label("pend"), asm.label("act")
    for line in (f"{pend}:", f"ld_s {ctl},r13", "nop", "btst #4,r13", f"bra ne,{pend},nop"):
        asm(line)
    return act


def _dump_test(base, size, method, fail_after=0):
    """Copy a region 256 bytes at a time into data RAM, then with Other Bus
    DMA into the runner's buffer, counting bytes done at RESULTS. It stops
    at the end of the buffer if that comes first."""
    def body(asm):
        rd_flags = (DUMP_CHUNK_BYTES // 4) << 16 | DMA_READ
        wr_flags = (DUMP_CHUNK_BYTES // 4) << 16
        fits = asm.label("fits")
        for line in (f"mv_s #${DUMP_PARAMS:08X},r1", "ld_s (r1),r18", "nop",
                     f"mv_s #${DUMP_PARAMS + 4:08X},r1", "ld_s (r1),r14", "nop",
                     f"lsr #{DUMP_CHUNK_BYTES.bit_length() - 1},r14",
                     f"mv_s #${base:08X},r19", "mv_s #0,r11",
                     f"mv_s #{size // DUMP_CHUNK_BYTES},r12",
                     "cmp r14,r12", f"bra le,{fits},nop", "mv_s r14,r12", f"{fits}:",
                     f"mv_s #${DUMP_WRITE_CMD:08X},r17",
                     f"mv_s #${wr_flags:08X},r13", "st_s r13,(r17)",
                     f"mv_s #${DUMP_WRITE_CMD + 8:08X},r16", f"mv_s #${DUMP_STAGE:08X},r13",
                     "st_s r13,(r16)",
                     f"mv_s #${DUMP_READ_CMD:08X},r16", f"mv_s #${rd_flags:08X},r13",
                     "st_s r13,(r16)",
                     f"mv_s #${DUMP_READ_CMD + 8:08X},r16", f"mv_s #${DUMP_STAGE:08X},r13",
                     "st_s r13,(r16)"):
            asm(line)
        top = asm.label("chunk")
        asm(f"{top}:")
        if method == "dma_local":
            asm(f"mv_s #${DUMP_WRITE_CMD + 8:08X},r16")
            asm("st_s r19,(r16)")
            asm(f"add #{DUMP_CHUNK_BYTES},r19")
        elif method == "ld":
            word = asm.label("word")
            for line in (f"mv_s #${DUMP_STAGE:08X},r15", f"mv_s #{DUMP_CHUNK_BYTES // 4},r14",
                         f"{word}:", "ld_s (r19),r13", "nop", "st_s r13,(r15)", "add #4,r19",
                         "add #4,r15", "sub #1,r14", f"bra ne,{word},nop"):
                asm(line)
        else:
            ctl, ptr = ("mdmactl", "mdmacptr") if method == "dma_main" else ("odmactl", "odmacptr")
            asm(f"mv_s #${DUMP_READ_CMD + 4:08X},r16")
            asm("st_s r19,(r16)")
            _dma_wait(asm, ctl)
            asm(f"mv_s #${DUMP_READ_CMD:08X},r15")
            asm(f"st_s r15,{ptr}")
            act = asm.label("act")
            for line in (f"{act}:", f"ld_s {ctl},r13", "nop", "and #$F,r13", f"bra ne,{act},nop",
                         f"add #{DUMP_CHUNK_BYTES},r19"):
                asm(line)
        asm(f"mv_s #${DUMP_WRITE_CMD + 4:08X},r16")
        asm("st_s r18,(r16)")
        # system RAM ($8xxxxxxx) is on the Other Bus, SDRAM on the Main Bus
        other, wrote = asm.label("odma"), asm.label("wrote")
        asm("btst #31,r18")
        asm(f"bra ne,{other},nop")
        for ctl, ptr in (("mdmactl", "mdmacptr"), ("odmactl", "odmacptr")):
            if ctl == "odmactl":
                asm(f"{other}:")
            _dma_wait(asm, ctl)
            asm(f"st_s r17,{ptr}")
            act = asm.label("act")
            for line in (f"{act}:", f"ld_s {ctl},r13", "nop", "and #$F,r13", f"bra ne,{act},nop"):
                asm(line)
            if ctl == "mdmactl":
                asm(f"bra {wrote},nop")
        asm(f"{wrote}:")
        asm(f"add #{DUMP_CHUNK_BYTES},r18")
        asm(f"add #{DUMP_CHUNK_BYTES},r11")
        asm.store("r11", 0)
        if fail_after:
            # Emulator-only: stop as a fault would, without the done marker.
            asm(f"cmp #{fail_after * DUMP_CHUNK_BYTES},r11")
            ok = asm.label("go")
            asm(f"bra ne,{ok},nop")
            asm("halt")
            asm("nop")
            asm("nop")
            asm(f"{ok}:")
        asm("sub #1,r12")
        asm(f"bra ne,{top},nop")
    return body


# Disc 1.8: pixel (bilinear) DMA between MPE 2's data RAM and SDRAM, in the
# 4 KB of SDRAM the runner sets aside for it. The command block is the SDK's (mml2d's mdmaCmdBlock):
# flags, SDRAM base, X (length << 16 | position), Y, MPE address. Each test
# clears 1 KB of SDRAM (or fills it with a pattern, for reads), runs one or
# two pixel DMAs, and reports the 1 KB (or, for reads, what arrived).
PIXDMA_SRC = SCRATCH              # pixels to write, in data RAM
PIXDMA_PATTERN = SCRATCH          # for reads: the 1 KB written to SDRAM first
# above every results area (a 512-pixel map's results reach $20100810)
PIXDMA_CMD = 0x20100E00
PIXDMA_ZERO = 0x20100E40
DMA_DUP = 1 << 26
# (name, mode bits, xsize (pixels / 8), x, y, xlen, ylen, source kind, read,
#  second DMA: (mode bits, source kind) or None)
PIXDMA_TESTS = [
    ("t4_corner", 4 << 4, 2, 0, 0, 8, 4, "w32", False, None),
    ("t4_offset", 4 << 4, 2, 3, 2, 5, 3, "w32", False, None),
    ("t4_xsize1", 4 << 4, 1, 0, 0, 8, 4, "w32", False, None),
    ("t4_cluster", 1 << 11 | 4 << 4, 2, 0, 0, 8, 4, "w32", False, None),
    ("t4_vertical", 1 << 8 | 4 << 4, 2, 0, 0, 4, 8, "w32", False, None),
    ("t4_backwards", 4 << 4 | 1, 2, 0, 0, 8, 1, "w32", False, None),
    ("t4_read", 4 << 4, 2, 0, 0, 8, 4, "w32", True, None),
    ("t4_read_cluster", 1 << 11 | 4 << 4, 2, 0, 0, 8, 4, "w32", True, None),
    ("t2_corner", 2 << 4, 2, 0, 0, 16, 2, "w16", False, None),
    ("t8_convert", 8 << 4, 2, 0, 0, 8, 2, "yuv", False, None),
    ("t5_z", 5 << 4, 2, 0, 0, 8, 2, "pz16", False, None),
    # target Z is 100 everywhere; the second write's Z alternates 50 and 150,
    # with ZZZ = 1: inhibit if target Z < transfer Z
    ("t5_zcompare", 5 << 4, 2, 0, 0, 8, 1, "z100", False, (5 << 4 | 1 << 1, "z50_150")),
]


def pixdma_value_names():
    return ["base", "pad1", "pad2", "pad3"] + [f"w{i}" for i in range(256)]


def _pixdma_source(asm, kind, at=PIXDMA_SRC, count=32):
    """32 longs at `at`: the pixels a write sends."""
    top = asm.label("src")
    asm(f"mv_s #${at:08X},r15")
    asm("mv_s #0,r13")
    asm(f"mv_s #{count},r14")
    asm(f"{top}:")
    if kind == "w32":       # $A5000000 + k * $10001
        lines = ["copy r13,r16", "lsl #16,r16", "or r13,r16", "mv_s #$A5000000,r17",
                 "or r17,r16"]
    elif kind == "w16":     # halfwords $5A00 + 2k, $5A00 + 2k + 1
        lines = ["copy r13,r16", "lsl #1,r16", "mv_s #$5A00,r17", "or r17,r16", "copy r16,r17",
                 "add #1,r17", "lsl #16,r16", "or r17,r16"]
    elif kind == "yuv":     # Y Cr Cb from k, low byte 0
        lines = ["copy r13,r16", "mv_s #$01030500,r17", "mul r17,r16,>>#0,r16", "nop",
                 "and #$FFFFFF00,r16"]
    elif kind == "pz16":    # pixel $4000 + k, Z $1000 + k
        lines = ["copy r13,r16", "add #$4000,r16", "lsl #16,r16", "copy r13,r17",
                 "add #$1000,r17", "or r17,r16"]
    elif kind == "z100":    # pixel $1111, Z 100
        lines = ["mv_s #$11110064,r16"]
    elif kind == "z50_150":  # pixel $2200 + k, Z 50 for even k, 150 for odd
        lines = ["copy r13,r16", "add #$2200,r16", "lsl #16,r16", "copy r13,r17", "and #1,r17",
                 "mv_s #100,r12", "mul r12,r17,>>#0,r17", "nop", "add #50,r17", "or r17,r16"]
    for line in lines + ["st_s r16,(r15)", "add #4,r15", "add #1,r13", "sub #1,r14",
                         f"bra ne,{top},nop"]:
        asm(line)


def _mdma_run(asm, cmd):
    asm(f"mv_s #${cmd:08X},r17")
    _dma_wait(asm, "mdmactl")
    asm("st_s r17,mdmacptr")
    act = asm.label("act")
    for line in (f"{act}:", "ld_s mdmactl,r13", "nop", "and #$F,r13", f"bra ne,{act},nop"):
        asm(line)


def _linear_1k(asm, read, internal_reg, dup=False):
    """Four 64-long linear DMAs between r18's 1 KB and internal_reg (or one
    long repeated, for a clear)."""
    flags = 64 << 16 | (DMA_READ if read else 0) | (DMA_DUP if dup else 0)
    top = asm.label("lin")
    for line in (f"mv_s r18,r20", f"mv_s {internal_reg},r21", "mv_s #4,r22", f"{top}:",
                 f"mv_s #${PIXDMA_CMD:08X},r16", f"mv_s #${flags:08X},r13", "st_s r13,(r16)",
                 "add #4,r16", "st_s r20,(r16)", "add #4,r16", "st_s r21,(r16)"):
        asm(line)
    _mdma_run(asm, PIXDMA_CMD)
    for line in ("add #256,r20", "" if dup else "add #256,r21", "sub #1,r22",
                 f"bra ne,{top},nop"):
        if line:
            asm(line)


def _pixdma_cmd(asm, mode, xsize, x, y, xlen, ylen, read, internal):
    flags = xsize << 16 | 3 << 14 | (DMA_READ if read else 0) | mode
    for line in (f"mv_s #${PIXDMA_CMD:08X},r16", f"mv_s #${flags:08X},r13", "st_s r13,(r16)",
                 "add #4,r16", "st_s r18,(r16)",
                 "add #4,r16", f"mv_s #${xlen << 16 | x:08X},r13", "st_s r13,(r16)",
                 "add #4,r16", f"mv_s #${ylen << 16 | y:08X},r13", "st_s r13,(r16)",
                 "add #4,r16", f"mv_s #${internal:08X},r13", "st_s r13,(r16)"):
        asm(line)
    _mdma_run(asm, PIXDMA_CMD)


def _pixdma_test(mode, xsize, x, y, xlen, ylen, kind, read, second):
    def body(asm):
        small = asm.label("small")
        for line in (f"mv_s #${DUMP_PARAMS + 8:08X},r1", "ld_s (r1),r18", "nop",
                     "cmp #0,r18", f"bra eq,{small},nop"):
            asm(line)
        asm.store("r18", 0)
        if read:
            # SDRAM gets word i = (2i) << 16 | (2i + 1)
            top = asm.label("pat")
            for line in (f"mv_s #${PIXDMA_PATTERN:08X},r15", "mv_s #0,r13", "mv_s #256,r14",
                         f"{top}:", "copy r13,r16", "lsl #17,r16", "copy r13,r17", "lsl #1,r17",
                         "add #1,r17", "or r17,r16", "st_s r16,(r15)", "add #4,r15",
                         "add #1,r13", "sub #1,r14", f"bra ne,{top},nop",
                         f"mv_s #${PIXDMA_PATTERN:08X},r23"):
                asm(line)
            _linear_1k(asm, False, "r23")
            _pixdma_cmd(asm, mode, xsize, x, y, xlen, ylen, True, 0x20100010)
        else:
            for line in (f"mv_s #${PIXDMA_ZERO:08X},r23", "mv_s #0,r13", "st_s r13,(r23)"):
                asm(line)
            _linear_1k(asm, False, "r23", dup=True)
            _pixdma_source(asm, kind)
            _pixdma_cmd(asm, mode, xsize, x, y, xlen, ylen, False, PIXDMA_SRC)
            if second:
                _pixdma_source(asm, second[1])
                _pixdma_cmd(asm, second[0], xsize, x, y, xlen, ylen, False, PIXDMA_SRC)
            asm("mv_s #$20100010,r23")
            _linear_1k(asm, True, "r23")
        asm(f"{small}:")
    return body


# Disc 1.9: the whole pixel layout. One pixel DMA writes a block whose
# pixels each carry their number; the test then reads the 4 KB back 256
# bytes at a time and, for every non-zero unit it finds, records where it
# was: the word index for 32-bit pixels (bit 15 set when the halves came out
# swapped), the halfword index for 16-bit ones.
# (name, mode bits, xsize, x, y, xlen, ylen, bits per pixel)
PIXMAP_TESTS = [
    ("t4_16x16", 4 << 4, 2, 0, 0, 16, 16, 32),
    ("t4_w32_16x8", 4 << 4, 4, 0, 0, 16, 8, 32),
    ("t4_w32_right", 4 << 4, 4, 16, 0, 16, 8, 32),
    ("t4_w8_8x32", 4 << 4, 1, 0, 0, 8, 32, 32),
    ("t4_w16_bottom", 4 << 4, 2, 0, 56, 16, 8, 32),
    ("t4_cluster_w32", 1 << 11 | 4 << 4, 4, 0, 0, 16, 8, 32),
    ("t2_w32_32x16", 2 << 4, 4, 0, 0, 32, 16, 16),
    ("t4_vertical_8x8", 1 << 8 | 4 << 4, 2, 0, 0, 8, 8, 32),
]
PIXMAP_STAGE = 0x20100C00   # 256 bytes of read-back at a time
PIXMAP_SRC = SCRATCH         # up to 1 KB of pixels (0x20100800-0x20100BFF)


def pixmap_value_names(xlen, ylen):
    return ["base", "pad1", "pad2", "pad3"] + [f"p{k}" for k in range(xlen * ylen)]


def _pixmap_test(mode, xsize, x, y, xlen, ylen, bits):
    n = xlen * ylen

    def body(asm):
        small = asm.label("small")
        for line in (f"mv_s #${DUMP_PARAMS + 8:08X},r1", "ld_s (r1),r18", "nop",
                     "cmp #0,r18", f"bra eq,{small},nop"):
            asm(line)
        asm.store("r18", 0)
        # clear the 4 KB, 1 KB at a time
        for line in (f"mv_s #${PIXDMA_ZERO:08X},r23", "mv_s #0,r13", "st_s r13,(r23)",
                     "mv_s r18,r24", "mv_s #4,r25"):
            asm(line)
        clr = asm.label("clr")
        asm(f"{clr}:")
        _linear_1k(asm, False, "r23", dup=True)
        for line in ("add #1024,r18", "sub #1,r25", f"bra ne,{clr},nop", "mv_s r24,r18"):
            asm(line)
        # the pixels: 32-bit $A5kk00kk (k < 256), or 16-bit $8000 | k
        top = asm.label("src")
        asm(f"mv_s #${PIXMAP_SRC:08X},r15")
        asm("mv_s #0,r13")
        asm(f"mv_s #{n if bits == 32 else n // 2},r14")
        asm(f"{top}:")
        if bits == 32:
            lines = ["copy r13,r16", "lsl #16,r16", "or r13,r16", "mv_s #$A5000000,r17",
                     "or r17,r16"]
        else:
            lines = ["copy r13,r16", "lsl #1,r16", "mv_s #$8000,r17", "or r17,r16",
                     "copy r16,r17", "add #1,r17", "lsl #16,r16", "or r17,r16"]
        for line in lines + ["st_s r16,(r15)", "add #4,r15", "add #1,r13", "sub #1,r14",
                             f"bra ne,{top},nop"]:
            asm(line)
        _pixdma_cmd(asm, mode, xsize, x, y, xlen, ylen, False, PIXMAP_SRC)
        # read back 16 x 256 bytes and record where each pixel is
        chunk, word, skip, store = (asm.label(s) for s in ("chunk", "word", "skip", "rec"))
        for line in ("mv_s #0,r24", "mv_s #16,r25", f"{chunk}:",
                     f"mv_s #${PIXDMA_CMD:08X},r16", f"mv_s #${64 << 16 | DMA_READ:08X},r13",
                     "st_s r13,(r16)", "add #4,r16", "st_s r18,(r16)", "add #4,r16",
                     f"mv_s #${PIXMAP_STAGE:08X},r13", "st_s r13,(r16)"):
            asm(line)
        _mdma_run(asm, PIXDMA_CMD)
        for line in (f"mv_s #${PIXMAP_STAGE:08X},r15", "mv_s #64,r14", f"{word}:",
                     "ld_s (r15),r13", "nop", "cmp #0,r13", f"bra eq,{skip},nop"):
            asm(line)
        if bits == 32:
            # k in the low byte of either half; swapped if the top byte is not $A5
            for line in ("copy r13,r16", "and #$FF,r16", "copy r13,r17", "lsr #24,r17",
                         "cmp #$A5,r17", "mv_s r24,r17", f"bra eq,{store},nop",
                         "or #$8000,r17", f"{store}:", "lsl #2,r16",
                         "mv_s #RESULTS+16,r20", "add r16,r20", "st_s r17,(r20)"):
                asm(line)
        else:
            # two halfwords, each $8000 | k, at halfword indexes 2i and 2i + 1
            for half, shift in ((0, 16), (1, 0)):
                miss = asm.label("h")
                for line in ("copy r13,r16", f"lsr #{shift},r16" if shift else "nop",
                             "and #$FFFF,r16", "btst #15,r16", f"bra eq,{miss},nop",
                             "and #$1FF,r16", "lsl #2,r16", "mv_s #RESULTS+16,r20", "add r16,r20",
                             "copy r24,r17", "lsl #1,r17", f"add #{half},r17", "st_s r17,(r20)",
                             f"{miss}:"):
                    if line != "nop":
                        asm(line)
        for line in (f"{skip}:", "add #4,r15", "add #1,r24", "sub #1,r14", f"bra ne,{word},nop",
                     "add #256,r18", "sub #1,r25", f"bra ne,{chunk},nop"):
            asm(line)
        asm(f"{small}:")
    return body


# Disc 1.10: the same, over the runner's whole 128 KB pixel buffer, with the
# map 32 KB in so that pixels landing before it are found too. A unit's
# value is its word (32-bit) or halfword (16-bit) index from the start of
# the buffer, with bit 31 set to say it was found and, for 32-bit units,
# bit 16 when the halves came out swapped. Z values are marked apart from
# the pixels: $5Akk00kk against $A5kk00kk, or $4000 + k against $8000 + k.
# Anything else non-zero is counted, with the last one and its index.
# (name, mode bits, xsize, x, y, xlen, ylen, kind, map offset in the buffer)
PIXMAP2_TESTS = [
    ("t4_w720", 4 << 4, 90, 0, 0, 16, 16, "p32", 0x8000),
    ("t4_w720_right", 4 << 4, 90, 704, 8, 16, 8, "p32", 0x8000),
    ("t2_w720", 2 << 4, 90, 0, 0, 16, 16, "p16", 0x8000),
    ("t4_w360", 4 << 4, 45, 0, 0, 16, 16, "p32", 0x8000),
    ("t4_w24", 4 << 4, 3, 0, 0, 24, 8, "p32", 0x8000),
    ("t4_cluster_w32_16x16", 1 << 11 | 4 << 4, 4, 0, 0, 16, 16, "p32", 0x8000),
    ("t4_cluster_w16_8x32", 1 << 11 | 4 << 4, 2, 0, 0, 8, 32, "p32", 0x8000),
    ("t4_cluster_w720", 1 << 11 | 4 << 4, 90, 0, 0, 16, 16, "p32", 0x8000),
    # Backward transfers, placed so that both readings (the block counts down
    # from x, or is filled from its far end) stay inside the map. Run 9's
    # backward 8 x 1 at x = 0 is repeated to find the pixels it lost.
    ("t4_A_x0_8x1", 4 << 4 | 1, 2, 0, 0, 8, 1, "p32", 0x8000),
    ("t4_A_x8_4x1", 4 << 4 | 1, 2, 8, 0, 4, 1, "p32", 0x8000),
    ("t4_A_4x4", 4 << 4 | 1, 2, 8, 4, 4, 4, "p32", 0x8000),
    ("t4_B_4x4", 1 << 9 | 4 << 4, 2, 8, 4, 4, 4, "p32", 0x8000),
    ("t4_BA_4x4", 1 << 9 | 4 << 4 | 1, 2, 8, 4, 4, 4, "p32", 0x8000),
    ("t4_VA_4x4", 1 << 8 | 4 << 4 | 1, 2, 8, 4, 4, 4, "p32", 0x8000),
    # Z: types 5 (16 + 16) and 6 (32 + 32), ZZZ = 0 (write without
    # comparing), and type 5 with ZZZ = 7 (pixels only)
    ("t5_z_16x8", 5 << 4, 2, 0, 0, 16, 8, "pz16", 0x8000),
    ("t5_z_w720", 5 << 4, 90, 0, 0, 16, 16, "pz16", 0x8000),
    ("t5_pixels_only", 5 << 4 | 7 << 1, 2, 0, 0, 16, 8, "pz16", 0x8000),
    ("t6_z_8x8", 6 << 4, 2, 0, 0, 8, 8, "pz32", 0x8000),
    ("t6_z_w32", 6 << 4, 4, 0, 0, 16, 8, "pz32", 0x8000),
    # a base off the 512-byte boundary
    ("t4_base80", 4 << 4, 2, 0, 0, 16, 8, "p32", 0x8080),
    ("t4_base200", 4 << 4, 2, 0, 0, 16, 8, "p32", 0x8200),
    # Disc 1.11: 8-bit pixels (type 3), $80 + k, recorded as byte indexes
    ("t3_w32_16x8", 3 << 4, 4, 0, 0, 16, 8, "p8", 0x8000),
    ("t3_w32_right", 3 << 4, 4, 16, 0, 16, 8, "p8", 0x8000),
    ("t3_w32_lower", 3 << 4, 4, 0, 8, 16, 8, "p8", 0x8000),
    # and 4-bit (type 1): a block of zeros with fifteen marked pixels at
    # PIXMAP_POINTS, pixel i holding i + 1, recorded as nibble indexes
    ("t1_w64_points", 1 << 4, 8, 0, 0, 64, 32, "p4pts", 0x8000),
    ("t1_w128_points", 1 << 4, 16, 0, 0, 64, 32, "p4pts", 0x8000),
]
PIX_BUF_BYTES = 0x20000
PIXMAP2_FOUND = 0x80000000
PIXMAP2_SWAPPED = 0x10000
PIXMAP_POINTS = [(0, 0), (1, 0), (2, 0), (4, 0), (8, 0), (16, 0), (32, 0), (0, 1), (0, 2),
                 (0, 4), (0, 8), (0, 16), (3, 5), (9, 10), (33, 17)]


def pixmap2_value_names(xlen, ylen, kind):
    n = xlen * ylen
    names = ["base", "others", "other_value", "other_index"]
    if kind == "p4pts":
        return names + [f"v{i + 1}" for i in range(len(PIXMAP_POINTS))]
    names += [f"p{k}" for k in range(n)]
    return names + ([f"z{k}" for k in range(n)] if kind.startswith("pz") else [])


def _pixmap2_source(asm, kind, n):
    """The pixels (and Zs) for pixel k, from PIXMAP_SRC."""
    top = asm.label("src")
    if kind == "p4pts":
        _pixmap2_points(asm, n)
        return
    words = {"p32": n, "p16": n // 2, "pz16": n, "pz32": n, "p8": n // 4}[kind]
    for line in (f"mv_s #${PIXMAP_SRC:08X},r15", "mv_s #0,r13", f"mv_s #{words},r14", f"{top}:"):
        asm(line)
    if kind in ("p32", "pz32"):     # $A5kk00kk, then for type 6 Z $5Akk00kk
        lines = ["copy r13,r16", "lsl #16,r16", "or r13,r16", "mv_s #$A5000000,r17",
                 "or r17,r16", "st_s r16,(r15)", "add #4,r15"]
        if kind == "pz32":
            lines += ["mv_s #$FF00FF,r17", "and r17,r16", "mv_s #$5A000000,r17", "or r17,r16",
                      "st_s r16,(r15)", "add #4,r15"]
    elif kind == "p8":            # bytes $80 + 4i to $80 + 4i + 3
        lines = ["copy r13,r16", "lsl #2,r16", "mv_s #$01010101,r17", "mul r17,r16,>>#0,r16",
                 "nop", "mv_s #$80818283,r17", "add r17,r16", "st_s r16,(r15)", "add #4,r15"]
    elif kind == "p16":           # halfwords $8000 + 2i, $8000 + 2i + 1
        lines = ["copy r13,r16", "lsl #1,r16", "mv_s #$8000,r17", "or r17,r16",
                 "copy r16,r17", "add #1,r17", "lsl #16,r16", "or r17,r16",
                 "st_s r16,(r15)", "add #4,r15"]
    else:                         # pixel $8000 + k, Z $4000 + k
        lines = ["copy r13,r16", "mv_s #$8000,r17", "or r17,r16", "lsl #16,r16",
                 "copy r13,r17", "mv_s #$4000,r2", "or r2,r17", "or r17,r16",
                 "st_s r16,(r15)", "add #4,r15"]
    for line in lines + ["add #1,r13", "sub #1,r14", f"bra ne,{top},nop"]:
        asm(line)


def _pixmap2_points(asm, n):
    """n 4-bit pixels, all 0 but PIXMAP_POINTS (in a 64-pixel-wide block)."""
    top = asm.label("src")
    for line in (f"mv_s #${PIXMAP_SRC:08X},r15", "mv_s #0,r13", f"mv_s #{n // 8},r14",
                 f"{top}:", "st_s r13,(r15)", "add #4,r15", "sub #1,r14", f"bra ne,{top},nop"):
        asm(line)
    longs = {}
    for i, (px, py) in enumerate(PIXMAP_POINTS):
        k = py * 64 + px
        longs[k // 8] = longs.get(k // 8, 0) | (i + 1) << (28 - 4 * (k % 8))
    for index, value in sorted(longs.items()):
        for line in (f"mv_s #${PIXMAP_SRC + 4 * index:08X},r15", f"mv_s #${value:08X},r13",
                     "st_s r13,(r15)"):
            asm(line)


def _pixmap2_test(mode, xsize, x, y, xlen, ylen, kind, offset):
    n = xlen * ylen
    zbase = 4 * (4 + n)  # results offset of z0

    def body(asm):
        small = asm.label("small")
        for line in (f"mv_s #${DUMP_PARAMS + 8:08X},r1", "ld_s (r1),r18", "nop",
                     "cmp #0,r18", f"bra eq,{small},nop"):
            asm(line)
        asm.store("r18", 0)
        # clear the buffer, 1 KB at a time
        for line in (f"mv_s #${PIXDMA_ZERO:08X},r23", "mv_s #0,r13", "st_s r13,(r23)",
                     "mv_s r18,r24", f"mv_s #{PIX_BUF_BYTES // 1024},r25"):
            asm(line)
        clr = asm.label("clr")
        asm(f"{clr}:")
        _linear_1k(asm, False, "r23", dup=True)
        for line in ("add #1024,r18", "sub #1,r25", f"bra ne,{clr},nop", "mv_s r24,r18"):
            asm(line)
        _pixmap2_source(asm, kind, n)
        asm(f"add #${offset:X},r18")
        _pixdma_cmd(asm, mode, xsize, x, y, xlen, ylen, False, PIXMAP_SRC)
        asm(f"sub #${offset:X},r18")
        # the results of a large block reach into the source: clear it, so
        # that a pixel not found reads 0
        zero = asm.label("zero")
        for line in (f"mv_s #${PIXMAP_SRC:08X},r15", "mv_s #256,r14", "mv_s #0,r13",
                     f"{zero}:", "st_s r13,(r15)", "add #4,r15", "sub #1,r14",
                     f"bra ne,{zero},nop"):
            asm(line)
        # read the buffer back 256 bytes at a time and classify every unit
        chunk, word, skip = asm.label("chunk"), asm.label("word"), asm.label("skip")
        for line in ("mv_s #0,r24", f"mv_s #{PIX_BUF_BYTES // 256},r25",
                     f"mv_s #${PIXMAP2_FOUND:08X},r26", "mv_s #0,r27",
                     f"{chunk}:",
                     f"mv_s #${PIXDMA_CMD:08X},r16", f"mv_s #${64 << 16 | DMA_READ:08X},r13",
                     "st_s r13,(r16)", "add #4,r16", "st_s r18,(r16)", "add #4,r16",
                     f"mv_s #${PIXMAP_STAGE:08X},r13", "st_s r13,(r16)"):
            asm(line)
        _mdma_run(asm, PIXDMA_CMD)
        for line in (f"mv_s #${PIXMAP_STAGE:08X},r15", "mv_s #64,r14", f"{word}:",
                     "ld_s (r15),r13", "nop", "cmp #0,r13", f"bra eq,{skip},nop"):
            asm(line)

        def other(asm, index_reg):
            for line in ("add #1,r27", "mv_s #RESULTS+4,r1", "st_s r27,(r1)",
                         "mv_s #RESULTS+8,r1", "st_s r13,(r1)", "mv_s #RESULTS+12,r1",
                         f"st_s {index_reg},(r1)"):
                asm(line)

        def record(asm, slot_base, value_reg):
            # r16 = k; results[slot_base / 4 + k] = value
            for line in ("lsl #2,r16", f"mv_s #RESULTS+{slot_base},r20", "add r16,r20",
                         f"st_s {value_reg},(r20)"):
                asm(line)

        if kind in ("p8", "p4pts"):
            # bytes (pixel $80 + k) or nibbles (pixel i + 1), from the top
            bits, per = (8, 4) if kind == "p8" else (4, 8)
            unit, nothing = asm.label("unit"), asm.label("none")
            for line in ("copy r13,r21", f"mv_s #{per},r22", f"{unit}:",
                         "copy r21,r16", f"lsr #{32 - bits},r16"):
                asm(line)
            if kind == "p8":
                asm("btst #7,r16")
                asm(f"bra eq,{nothing},nop")
                asm("and #$7F,r16")
            else:
                asm("cmp #0,r16")
                asm(f"bra eq,{nothing},nop")
                asm("sub #1,r16")
            for line in ("copy r24,r17", f"lsl #{per.bit_length() - 1},r17", f"add #{per},r17",
                         "sub r22,r17", "or r26,r17"):
                asm(line)
            record(asm, 16, "r17")
            for line in (f"{nothing}:", f"lsl #{bits},r21", "sub #1,r22", f"bra ne,{unit},nop"):
                asm(line)
        elif kind in ("p32", "pz32"):
            found, swapped = asm.label("whole"), asm.label("swapped")
            is_z, odd, out = asm.label("z"), asm.label("odd"), asm.label("out")
            for line in ("copy r24,r17", "or r26,r17", "copy r13,r16", "and #$FF,r16",
                         "copy r13,r2", "lsr #24,r2", "cmp #$A5,r2", f"bra eq,{found},nop",
                         "cmp #$5A,r2", f"bra eq,{is_z},nop",
                         "copy r13,r2", "lsr #8,r2", "and #$FF,r2",
                         f"mv_s #${PIXMAP2_SWAPPED:X},r21", "or r21,r17",
                         "cmp #$A5,r2", f"bra eq,{found},nop",
                         "cmp #$5A,r2", f"bra eq,{is_z},nop",
                         f"bra {odd},nop"):
                asm(line)
            asm(f"{found}:")
            record(asm, 16, "r17")
            asm(f"bra {out},nop")
            asm(f"{is_z}:")
            record(asm, zbase, "r17")
            asm(f"bra {out},nop")
            asm(f"{odd}:")
            other(asm, "r24")
            asm(f"{out}:")
        else:
            # two halfwords, at halfword indexes 2i and 2i + 1
            for half, shift in ((0, 16), (1, 0)):
                miss, pix, odd, out = (asm.label(s) for s in ("h", "pix", "odd", "out"))
                for line in ("copy r13,r16", f"lsr #{shift},r16" if shift else "",
                             "and #$FFFF,r16", "cmp #0,r16", f"bra eq,{miss},nop",
                             "copy r24,r17", "lsl #1,r17", f"add #{half},r17", "or r26,r17",
                             "btst #15,r16", f"bra ne,{pix},nop"):
                    if line:
                        asm(line)
                if kind == "pz16":
                    for line in ("btst #14,r16", f"bra eq,{odd},nop", "and #$FF,r16"):
                        asm(line)
                    record(asm, zbase, "r17")
                    asm(f"bra {out},nop")
                else:
                    asm(f"bra {odd},nop")
                asm(f"{pix}:")
                asm("and #$1FF,r16")
                record(asm, 16, "r17")
                asm(f"bra {out},nop")
                asm(f"{odd}:")
                asm("copy r17,r22")
                other(asm, "r22")
                asm(f"{out}:")
                asm(f"{miss}:")
        for line in (f"{skip}:", "add #4,r15", "add #1,r24", "sub #1,r14", f"bra ne,{word},nop",
                     "add #256,r18", "sub #1,r25", f"bra ne,{chunk},nop"):
            asm(line)
        asm(f"{small}:")
    return body


def generate_t9(cap=None):
    """cap limits each region's size: the emulator streams audio far slower
    than the player, so its build dumps less."""
    blocks, tests = [], []
    regions = DUMP_REGIONS + [("fault_after_2", 0x20100000, 0x800, "ld", (1,))]
    for i, (name, base, size, method, mpes) in enumerate(regions):
        size = min(size, cap) if cap else size
        entry = f"_t9_{name}"
        fail = 2 if name == "fault_after_2" else 0
        blocks.append(test_block(entry, _dump_test(base, size, method, fail)))
        for m in mpes:
            t = {"id": 16 + i * 4 + m, "name": f"{name}_mpe{m}", "group": 9, "mpe": m,
                 "entry": entry, "kind": "dump", "risk": 9, "values": ["bytes", "crc"],
                 "params": {"base": base, "size": size, "method": method},
                 "timeout_us": 10_000_000}
            if fail:
                t.update(nuance_only=True, expect_fault=True)
            tests.append(t)
    # pixel DMA, on MPE 2, after every dump
    for i, (name, mode, xsize, x, y, xlen, ylen, kind, read, second) in enumerate(PIXDMA_TESTS):
        entry = f"_t9p_{name}"
        blocks.append(test_block(entry, _pixdma_test(mode, xsize, x, y, xlen, ylen, kind, read,
                                                     second)))
        tests.append({"id": 0x200 + i, "name": f"pixdma_{name}_mpe2", "group": 9, "mpe": 2,
                      "entry": entry, "kind": "functional", "risk": 9,
                      "values": pixdma_value_names(),
                      "params": {"mode": mode, "xsize": xsize, "x": x, "y": y, "xlen": xlen,
                                 "ylen": ylen, "read": read},
                      # Nuance's libretro core crashes on vertical and backward
                      # pixel DMA
                      **({"player_only": True} if mode & (1 << 9 | 1 << 8 | 1) else {})})
    for i, (name, mode, xsize, x, y, xlen, ylen, bits) in enumerate(PIXMAP_TESTS):
        entry = f"_t9m_{name}"
        blocks.append(test_block(entry, _pixmap_test(mode, xsize, x, y, xlen, ylen, bits)))
        tests.append({"id": 0x280 + i, "name": f"pixmap_{name}_mpe2", "group": 9, "mpe": 2,
                      "entry": entry, "kind": "functional", "risk": 9,
                      "values": pixmap_value_names(xlen, ylen),
                      "params": {"mode": mode, "xsize": xsize, "x": x, "y": y, "xlen": xlen,
                                 "ylen": ylen, "bits": bits},
                      **({"player_only": True} if mode & (1 << 9 | 1 << 8 | 1) else {})})
    for i, (name, mode, xsize, x, y, xlen, ylen, kind, offset) in enumerate(PIXMAP2_TESTS):
        entry = f"_t9n_{name}"
        blocks.append(test_block(entry, _pixmap2_test(mode, xsize, x, y, xlen, ylen, kind,
                                                      offset)))
        tests.append({"id": 0x2C0 + i, "name": f"pixmap2_{name}_mpe2", "group": 9, "mpe": 2,
                      "entry": entry, "kind": "functional", "risk": 9,
                      "values": pixmap2_value_names(xlen, ylen, kind),
                      "params": {"mode": mode, "xsize": xsize, "x": x, "y": y, "xlen": xlen,
                                 "ylen": ylen, "kind": kind, "offset": offset},
                      **({"player_only": True} if mode & (1 << 9 | 1 << 8 | 1) else {})})
    return header("T9: dumps") + "".join(blocks), tests


# T0: boot details ----------------------------------------------------------

# mpectl_*: the MPE's own mpectl, and whether bits 7 (daWrBrkEn) and 11
# (intToHost), which MPEs 1 and 2 read set on the player, clear and stay
# clear: read; write 0x440 (both clears) and read; wait and read again.
MPECTL_ADDR, EXCEPHALTEN_ADDR = 0x20500000, 0x20500030
MPECTL_WAIT = 2000


def mpectl_value_names():
    return ["mpectl", "excephalten", "after_clear", "later"]


def _mpectl_test():
    def body(asm):
        asm(f"mv_s #${MPECTL_ADDR:08X},r2")
        asm("ld_s (r2),r10")
        asm("nop")
        asm.store("r10", 0)
        asm(f"mv_s #${EXCEPHALTEN_ADDR:08X},r3")
        asm("ld_s (r3),r10")
        asm("nop")
        asm.store("r10", 1)
        asm("mv_s #$440,r10")
        asm("st_s r10,(r2)")
        asm("nop")
        asm("ld_s (r2),r10")
        asm("nop")
        asm.store("r10", 2)
        asm.loop(MPECTL_WAIT)
        asm("ld_s (r2),r10")
        asm("nop")
        asm.store("r10", 3)
    return body


# cachectl_*: MPEs 1 and 2 have no caches, and read 0 in dcachectl and
# icachectl; whether a write sticks: read both, write MPE 0's values, read,
# write 0, read.
DCACHECTL_ADDR, ICACHECTL_ADDR = 0x20500FF8, 0x20500FFC


def cachectl_value_names():
    return [f"{r}_{s}" for s in ("before", "written", "cleared") for r in ("dcachectl", "icachectl")]


def _cachectl_test():
    def body(asm):
        asm(f"mv_s #${DCACHECTL_ADDR:08X},r2")
        asm(f"mv_s #${ICACHECTL_ADDR:08X},r3")
        for i, values in enumerate((None, (0x211, 0x32), (0, 0))):
            if values:
                dc, ic = values
                asm(f"mv_s #${dc:X},r10")
                asm("st_s r10,(r2)")
                asm(f"mv_s #${ic:X},r10")
                asm("st_s r10,(r3)")
                asm("nop")
            asm("ld_s (r2),r10")
            asm("nop")
            asm.store("r10", 2 * i)
            asm("ld_s (r3),r10")
            asm("nop")
            asm.store("r10", 2 * i + 1)
    return body


# host_*: the external host interface's registers over the Communication
# Bus (unit 72), if it answers; VM Labs' manual has the chip's version in
# the top byte of the host's interrupt status. No retry: an absent unit
# fails the send and reads -1.
COMM_HOST = 72
HOST_REGS = range(0, 0x40, 4)


def host_value_names():
    return [f"host_{r:02x}" for r in HOST_REGS]


def _host_test():
    def body(asm):
        for i, reg in enumerate(HOST_REGS):
            asm.comm_read(COMM_HOST, reg, "r10", retry=False)
            asm.store("r10", i)
    return body


# dabreak_*: the data address breakpoint. dabreak is set and one of
# mpectl's enables (daRdBrkEn, bit 5; daWrBrkEn, bit 7), excephalten has
# the breakpoint's halt off, so the MPE goes on with excepsrc bit 3 (and
# intsrc's exception bit) set, then one access is made. VM Labs' manual:
# any access covering the dabreak byte triggers, and on Aries 2 the two
# st_s immediate-to-address forms do not.
DABREAK_ADDR, EXCEPSRC_ADDR, EXCEPCLR_ADDR = 0x205002F0, 0x20500010, 0x20500020
INTSRC_ADDR, INTCLR_ADDR = 0x205000D0, 0x205000E0
DA_TARGET = SCRATCH + 0x40
DA_READ, DA_WRITE = 0x20, 0x80
# name, enable, dabreak, access (r2 points at DA_TARGET)
DABREAK_CASES = [
    ("st_s", DA_WRITE, DA_TARGET, "st_s r10,(r2)"),
    ("ld_s", DA_READ, DA_TARGET, "ld_s (r2),r10"),
    ("ld_s_wr", DA_WRITE, DA_TARGET, "ld_s (r2),r10"),
    ("st_s_rd", DA_READ, DA_TARGET, "st_s r10,(r2)"),
    ("ld_s_next", DA_READ, DA_TARGET + 4, "ld_s (r2),r10"),
    ("ld_s_byte3", DA_READ, DA_TARGET + 3, "ld_s (r2),r10"),
    ("ld_v", DA_READ, DA_TARGET + 8, "ld_v (r2),v3"),
    ("st_v", DA_WRITE, DA_TARGET + 12, "st_v v3,(r2)"),
    ("ld_b", DA_READ, DA_TARGET, "ld_b (r2),r10"),
    ("ld_b_other", DA_READ, DA_TARGET + 1, "ld_b (r2),r10"),
    ("ld_w_byte1", DA_READ, DA_TARGET + 1, "ld_w (r2),r10"),
    ("st_s_abs", DA_WRITE, DA_TARGET, f"st_s r10,${DA_TARGET:08X}"),
    ("st_s_imm", DA_WRITE, DA_TARGET, f"st_s #$12,${DA_TARGET:08X}"),
    ("st_s_imm32", DA_WRITE, DA_TARGET, f"st_s #$12345678,${DA_TARGET:08X}"),
    ("off", 0, DA_TARGET, "st_s r10,(r2)"),
]


def dabreak_value_names():
    return ["excepsrc", "intsrc", "mpectl"]


def _dabreak_test(enable, dabreak, access):
    def body(asm):
        for addr, value in ((EXCEPHALTEN_ADDR, 0xFFFFFFF7), (EXCEPCLR_ADDR, 0x1FFF), (INTCLR_ADDR, 0xFFFFFFFF),
                            (DABREAK_ADDR, dabreak), (MPECTL_ADDR, 0x450), (MPECTL_ADDR, enable)):
            asm(f"mv_s #${value:08X},r10")
            asm(f"st_s r10,${addr:08X}")
        asm(f"mv_s #${DA_TARGET:08X},r2")
        asm("mv_s #$5A5A5A5A,r10")
        asm("nop")
        asm(access)
        for _ in range(4):
            asm("nop")
        for i, addr in enumerate((EXCEPSRC_ADDR, INTSRC_ADDR, MPECTL_ADDR)):
            asm(f"ld_s ${addr:08X},r11")
            asm("nop")
            asm.store("r11", i)
        for addr, value in ((MPECTL_ADDR, 0x450), (EXCEPCLR_ADDR, 0x1FFF), (INTCLR_ADDR, 1),
                            (EXCEPHALTEN_ADDR, 0xFFFFFFFF)):
            asm(f"mv_s #${value:08X},r10")
            asm(f"st_s r10,${addr:08X}")
    return body


# dmamiss_*: VM Labs' Aries 2 bug list says a data cache miss during a
# Main Bus DMA can load wrong data, though the right data reaches the cache.
# MPE 0, in the runner's pixel buffer (Main Bus SDRAM): a line is written
# by DMA with a pattern; a 64-long DMA (read or write) is started, and
# after a gap of nops a word of the line is loaded (a miss); when the DMA
# is done the word is loaded again (a hit), and its neighbour.
DMAMISS_STAGE, DMAMISS_CMD, DMAMISS_LONG_CMD = 0x20101900, 0x20101800, 0x20101840
DMAMISS_LONG_LOCAL = 0x20101C00
DMAMISS_LONGS = 64
DMAMISS_CASES = [(rw, gap) for rw in ("read", "write") for gap in (0, 4, 16)]


def dmamiss_value_names():
    return ["miss", "hit", "next", "pattern"]


def _dmamiss_test(index, rw, gap):
    def body(asm):
        for line in (f"mv_s #${DUMP_PARAMS + 8:08X},r1", "ld_s (r1),r18", "nop",
                     f"add #${0x8000 + index * 0x100:X},r18", "mv_s r18,r19", "add #$1000,r19"):
            asm(line)
        pattern = 0xC0000000 | index << 16
        top = asm.label("fill")
        for line in (f"mv_s #${DMAMISS_STAGE:08X},r15", f"mv_s #${pattern:08X},r13", "mv_s #16,r14",
                     f"{top}:", "st_s r13,(r15)", "add #4,r15", "add #1,r13", "sub #1,r14",
                     f"bra ne,{top},nop"):
            asm(line)
        # the line, by DMA
        for off, value in ((0, 16 << 16), (8, DMAMISS_STAGE)):
            asm(f"mv_s #${value:08X},r13")
            asm(f"st_s r13,${DMAMISS_CMD + off:08X}")
        asm(f"st_s r18,${DMAMISS_CMD + 4:08X}")
        _policy_dma(asm, DMAMISS_CMD)
        # the long DMA, left running
        flags = DMAMISS_LONGS << 16 | (DMA_READ if rw == "read" else 0)
        for off, value in ((0, flags), (8, DMAMISS_LONG_LOCAL)):
            asm(f"mv_s #${value:08X},r13")
            asm(f"st_s r13,${DMAMISS_LONG_CMD + off:08X}")
        asm(f"st_s r19,${DMAMISS_LONG_CMD + 4:08X}")
        asm(f"mv_s #${DMAMISS_LONG_CMD:08X},r17")
        _dma_wait(asm, "mdmactl")
        asm("st_s r17,mdmacptr")
        for _ in range(gap):
            asm("nop")
        asm("ld_s (r18),r24")
        asm("nop")
        act = asm.label("act")
        for line in (f"{act}:", "ld_s mdmactl,r13", "nop", "and #$F,r13", f"bra ne,{act},nop",
                     "ld_s (r18),r25", "nop", "add #4,r18", "ld_s (r18),r26", "nop",
                     f"mv_s #${pattern:08X},r27"):
            asm(line)
        for i, reg in enumerate(("r24", "r25", "r26", "r27")):
            asm.store(reg, i)
    return body


def generate_t0_boot():
    asm, tests = header("T0: boot details"), []
    asm += test_block("_t0_mpectl", _mpectl_test())
    for m in range(3):
        tests.append({"id": 0x100 + m, "name": f"mpectl_mpe{m}", "group": 0, "mpe": m,
                      "entry": "_t0_mpectl", "kind": "identity", "risk": 1,
                      "values": mpectl_value_names()})
    asm += test_block("_t0_host", _host_test())
    tests.append({"id": 0x120, "name": "host_mpe1", "group": 0, "mpe": 1, "entry": "_t0_host",
                  "kind": "identity", "risk": 2, "values": host_value_names()})
    for i, (name, enable, dabreak, access) in enumerate(DABREAK_CASES):
        entry = f"_t0_dabreak_{name}"
        asm += test_block(entry, _dabreak_test(enable, dabreak, access))
        tests.append({"id": 0x130 + i, "name": f"dabreak_{name}_mpe1", "group": 0, "mpe": 1,
                      "entry": entry, "kind": "identity", "risk": 2, "values": dabreak_value_names()})
    for i, (rw, gap) in enumerate(DMAMISS_CASES):
        name = f"dmamiss_{rw}_{gap}"
        asm += test_block(f"_t0_{name}", _dmamiss_test(i, rw, gap))
        tests.append({"id": 0x150 + i, "name": f"{name}_mpe0", "group": 0, "mpe": 0,
                      "entry": f"_t0_{name}", "kind": "identity", "risk": 2,
                      "values": dmamiss_value_names()})
    asm += test_block("_t0_cachectl", _cachectl_test())
    for m in (1, 2):
        tests.append({"id": 0x110 + m, "name": f"cachectl_mpe{m}", "group": 0, "mpe": m,
                      "entry": "_t0_cachectl", "kind": "identity", "risk": 1,
                      "values": cachectl_value_names()})
    return asm, tests


def _toml_value(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, str):
        return '"' + v + '"'
    if isinstance(v, list):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{k} = {_toml_value(x)}" for k, x in v.items()) + " }"
    return str(v)


def write_tests_toml(tests, path):
    lines = ["# Generated by host/nuonprobe/gen_timing.py. Do not edit."]
    for t in tests:
        lines.append("\n[[test]]")
        lines += [f"{k} = {_toml_value(v)}" for k, v in t.items()]
    Path(path).write_text("\n".join(lines) + "\n")


def main(argv=None):
    p = argparse.ArgumentParser(description="Generate the probe's timing tests")
    p.add_argument("forms_dir", help="suite/forms")
    p.add_argument("out_dir")
    p.add_argument("--nuance", action="store_true", help="the emulator build: smaller dumps")
    args = p.parse_args(argv)
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "t0_video.s").write_text(generate_t0_video())
    (out / "t1_timebase.s").write_text(generate_t1())
    for name, group in (("t2_instructions", 2), ("t3_hazards", 3), ("t4_memory", 4),
                        ("t5_dma", 5)):
        forms = load_forms(Path(args.forms_dir) / f"{name}.toml")
        if group == 4:
            forms += _store_alloc_forms() + _ways_forms() + _replace_forms() + row_forms()
        asm, tests = generate_forms(forms, group)
        if group == 4:
            extra_asm, extra_tests = generate_t4_extra()
            asm += extra_asm
            tests += extra_tests
        if group == 5:
            extra_asm, extra_tests = generate_t5_extra()
            asm += extra_asm
            tests += extra_tests
            asm += "".join(_partner_dma(bus) for bus in sorted(
                {f.partner_entry.rsplit("_", 1)[1] for f in forms if f.partner_entry}))
        (out / f"{name}.s").write_text(asm)
        write_tests_toml(tests, out / f"{name}.toml")
    for name, gen in (("t6_comm", generate_t6), ("t7_irq", generate_t7),
                      ("t8_functional", generate_t8),
                      ("t9_dumps", lambda: generate_t9(0x1000 if args.nuance else None)),
                      ("t0_boot", generate_t0_boot)):
        asm, tests = gen()
        (out / f"{name}.s").write_text(asm)
        write_tests_toml(tests, out / f"{name}.toml")


if __name__ == "__main__":
    main()
