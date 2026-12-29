# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
"""Run the probe's MPE tests in MAME and compare them with a hardware run.

Each test's code is taken out of the link build's ELF, between its entry
label and <entry>_end, the same block the probe copies to an MPE's
instruction RAM. mame_bench.lua loads and runs the blocks one by one on the
n501 machine's MPEs and prints a line per test; compare() checks the values
against a results.json from the player.
"""

import json
import os
import re
import struct
import subprocess
import zlib
from pathlib import Path

from . import results

LUA_SCRIPT = Path(__file__).with_name("mame_bench.lua")
DEFAULT_TIMEOUT_MS = 100

# Values that hold what the test before left behind on the MPE (its flags,
# a vector element ld_p does not write, what instruction RAM held, the data
# cache's way pointer where a test does not record where it started,
# the cache), which depends on the order tests ran in, not on the core.
CARRIED = re.compile(r"^(cc_at_start|start_.*|ld_p\d+_3|iram_before|dcachectl)$")
# Timing values: video timing generator and timer stamps around a timed
# body, compared once the core counts cycles.
TIMING = re.compile(r"^(body|over)_|(^|_)(vcnt2?|hcnt|timerpre|timer[0-2])$")
# What timing tests are compared by instead: the figures results.py derives
# from the stamps, which take out the stamps' own cost and the start time.
TIMING_FIGURES = ("cycles_per_group", "cycles_per_packet", "read_cost_vdg_ticks", "loop_vdg_ticks",
                  "trace_hit_ticks", "trace_miss_ticks")
TIMING_TOLERANCE = 0.02
# DMA times on the player vary more between runs: up to 11.5% between runs
# 12 and 15 for the same T5 test, so T5 is compared within 12%.
DMA_TOLERANCE = 0.12
# dmatick tests sum the ticks their transfers were active: compared by the
# time per transfer, within DMA_TOLERANCE.
DMA_TICKS = "active_ticks"


def _tolerance(spec):
    return DMA_TOLERANCE if spec.get("group") == 5 else TIMING_TOLERANCE


def _dma_ticks_diff(spec, hw, values, who="mame"):
    """None when the ticks per transfer agree, else a description."""
    names = spec["values"]
    mine = dict(zip(names, values))
    a = hw["values"][DMA_TICKS] / max(hw["values"]["repeats"], 1)
    b = (mine.get(DMA_TICKS) or 0) / max(mine.get("repeats") or 0, 1)
    if abs(a - b) > _tolerance(spec) * max(abs(a), 1e-9):
        return f"ticks_per_transfer: hw {a} {who} {b}"
    return None


def _is_trace(spec):
    """A cache trace test: its values are stamps, compared by which loads
    missed and how long a hit and a miss took."""
    return spec.get("entry", "").startswith("_t4_trace_")


def _timing_diff(spec, hw, values, who="mame"):
    """None when the derived figures agree within the tolerance, a
    description of the first that does not, or False when the emulator's
    stamps give no figures (no clock to read)."""
    mine = results._derive(spec, dict(zip(spec["values"], values)))
    theirs = hw.get("derived") or results._derive(spec, hw["values"])
    if theirs.get("trace_misses") != mine.get("trace_misses"):
        return f"trace_misses: hw {theirs.get('trace_misses')} {who} {mine.get('trace_misses')}"
    figures = [f for f in TIMING_FIGURES if theirs.get(f) is not None]
    if not figures or any(mine.get(f) is None for f in figures):
        return False
    for f in figures:
        a, b = theirs.get(f), mine.get(f)
        if a is None or b is None or abs(a - b) > _tolerance(spec) * max(abs(a), 1e-9):
            return f"{f}: hw {a} {who} {b}"
    return None

SHT_PROGBITS = 1
SHT_SYMTAB = 2


def _sections(data):
    if data[:4] != b"\x7fELF" or data[4] != 1 or data[5] != 2:
        raise ValueError("not a 32-bit big-endian ELF file")
    shoff, = struct.unpack_from(">I", data, 0x20)
    shentsize, shnum = struct.unpack_from(">HH", data, 0x2E)
    secs = []
    for i in range(shnum):
        name, stype, flags, addr, off, size, link, info, align, entsize = \
            struct.unpack_from(">10I", data, shoff + i * shentsize)
        secs.append({"type": stype, "addr": addr, "off": off, "size": size,
                     "link": link, "entsize": entsize})
    return secs


def elf_symbols(path):
    data = Path(path).read_bytes()
    secs = _sections(data)
    syms = {}
    for s in secs:
        if s["type"] != SHT_SYMTAB:
            continue
        strtab = secs[s["link"]]
        for off in range(s["off"], s["off"] + s["size"], s["entsize"] or 16):
            name, value = struct.unpack_from(">II", data, off)
            if not name:
                continue
            start = strtab["off"] + name
            end = data.index(b"\0", start)
            syms[data[start:end].decode("latin-1")] = value
    return syms


def elf_bytes(path, start, end):
    data = Path(path).read_bytes()
    for s in _sections(data):
        if s["type"] == SHT_PROGBITS and s["addr"] <= start and end <= s["addr"] + s["size"]:
            off = s["off"] + start - s["addr"]
            return data[off:off + end - start]
    raise ValueError(f"{start:08x}-{end:08x} is not in a loaded section")


def bench_tests(elf, suite, only=None, timeout_ms=DEFAULT_TIMEOUT_MS):
    """The suite's tests that run on MPE 0, 1 or 2, with their code, and
    the code their partner MPE runs meanwhile, if they have one. The probe's
    own tests on MPE 3 are left out.
    """
    syms = elf_symbols(elf)
    pattern = re.compile(only) if only else None
    tests = []
    for t in suite["tests"]:
        if t["mpe"] not in (0, 1, 2):
            continue
        if pattern and not pattern.search(t["name"]):
            continue
        start, end = syms.get(t["entry"]), syms.get(t["entry"] + "_end")
        if start is None or end is None:
            continue
        test = {"name": t["name"], "mpe": t["mpe"], "entry": start, "kind": t["kind"],
                "code": elf_bytes(elf, start, end), "nvalues": len(t["values"]),
                "timeout_ms": min(timeout_ms, t["timeout_us"] // 1000 + 1)}
        if t.get("partner_entry"):
            p_start = syms.get(t["partner_entry"])
            p_end = syms.get(t["partner_entry"] + "_end")
            if p_start is None or p_end is None:
                continue
            test["partner"] = {"mpe": t["partner_mpe"], "code": elf_bytes(elf, p_start, p_end)}
        tests.append(test)
    return tests


def dump_params(hw_results):
    """What the probe leaves at 20100F00 for each test: its dump buffer,
    the buffer's size and its pixel buffer. The window tests read the first
    back, so it is taken from the hardware run when it is there."""
    params = [0x40200000, 0x200000, 0x40400000, 0]
    tests = sorted(hw_results.get("tests", {}).items())
    for name, t in tests:
        if name.startswith("window_dtram_") and t["status"] == "ok" and "own" in t["values"]:
            params[0] = t["values"]["own"]
            break
    for name, t in tests:
        if name.startswith(("pixmap", "pixdma")) and t["status"] == "ok" and t["values"].get("base"):
            params[2] = t["values"]["base"]
            break
    return params


START_TAG = re.compile(r"^start_s(\d+)w(\d+)$")
PICTURE_FLAGS = re.compile(r"^picture dma flags ([0-9A-Fa-f]{8})(?: at [0-9A-Fa-f]+, filter (\d))?")


def picture(hw_results):
    """The pixel type of the picture the runner showed and its vertical
    filter's taps, from its log: the runs before the probe logged them
    all showed a 32-bit one (type 4) through the 2-tap filter."""
    for line in hw_results.get("log", []):
        m = PICTURE_FLAGS.match(line)
        if m:
            return int(m.group(1), 16) >> 4 & 15, int(m.group(2) or 2)
    return 4, 2


def start_state(hw_test):
    """Writes that put MPE 0's data cache where the player's was when a
    test began: the tags (set s, way w at 20400000 + w * 100 + s * 4) and
    dcachectl, from the start_* values such a test records."""
    writes = []
    values = hw_test.get("values", {}) if hw_test else {}
    for name, v in sorted(values.items()):
        m = START_TAG.match(name)
        if m:
            writes.append((0x20400000 + int(m.group(2)) * 0x100 + int(m.group(1)) * 4, v))
    if "start_dcachectl" in values:
        writes.append((0x20500FF8, values["start_dcachectl"]))
    return writes


def write_lua_data(tests, path, params, picture=(4, 2)):
    lines = ["return {", "params = { " + ", ".join(f"0x{v:X}" for v in params) + " },",
             f"picture_type = {picture[0]}, picture_filter = {picture[1]},", "tests = {"]
    for t in tests:
        lines.append(f'  {{ name = "{t["name"]}", mpe = {t["mpe"]}, code = "{t["code"].hex()}", '
                     f'nvalues = {t["nvalues"]}, timeout_ms = {t["timeout_ms"]}, '
                     f'kind = "{t.get("kind", "functional")}", '
                     "pre = { " + ", ".join(f"{{ 0x{a:08X}, 0x{v:X} }}" for a, v in t.get("pre", ()))
                     + " }"
                     + (f', partner = {{ mpe = {t["partner"]["mpe"]}, code = "{t["partner"]["code"].hex()}" }}'
                        if t.get("partner") else "")
                     + " },")
    lines += ["}", "}"]
    Path(path).write_text("\n".join(lines) + "\n")


def run_mame(mame, rompath, data_lua, out_txt, seconds=600, log=False):
    env = dict(os.environ, NUON_BENCH_DATA=str(data_lua), NUON_BENCH_OUT=str(out_txt),
               SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
    cmd = [str(mame), "n501", "-rompath", str(rompath), "-video", "none", "-sound", "none",
           "-nothrottle", "-skip_gameinfo", "-noreadconfig", "-autoboot_script", str(LUA_SCRIPT)]
    if log:
        cmd.append("-log")
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=seconds,
                          cwd=Path(out_txt).parent)
    out = Path(out_txt)
    if not out.exists():
        raise RuntimeError(f"MAME wrote no results (exit {proc.returncode}):\n"
                           f"{proc.stdout[-2000:]}{proc.stderr[-2000:]}")
    return out.read_text().splitlines()


def parse_output(lines):
    """Lines 'bench <name> <status> <hex values...>', and before a dump
    test's line 'dump <name> <hex bytes>': what it copied to the dump
    buffer, which becomes its second value, the probe's CRC. Anything else
    is ignored."""
    got, dumps = {}, {}
    for line in lines:
        fields = line.split()
        if len(fields) >= 2 and fields[0] == "dump":
            dumps[fields[1]] = bytes.fromhex(fields[2]) if len(fields) > 2 else b""
        if len(fields) < 3 or fields[0] != "bench":
            continue
        values = [int(v, 16) for v in fields[3:]]
        if fields[1] in dumps and values:
            values = [values[0], zlib.crc32(dumps.pop(fields[1]))]
        got[fields[1]] = {"status": fields[2], "values": values}
    return got


def _expected(hw_test, spec):
    if hw_test["status"] == "fault":
        names = ["excepsrc", "pcexec"]
    else:
        names = spec["values"]
    return names, [hw_test["values"].get(n) for n in names]


def compare(bench, hw_results, suite, who="mame"):
    """Per test: status 'ok' (all values match), 'diff', 'status' (one ran
    to the end and the other did not), 'timing' (it only has timing values,
    and the emulator gave no stamps to compare), or 'missing' (not run
    there); who names the emulator in the descriptions.
    A timing test's stamps count as one value: its derived figures, which
    must be within TIMING_TOLERANCE of the player's (DMA_TOLERANCE for
    DMA); so does a dmatick test's active time, per transfer."""
    out = {}
    for spec in suite["tests"]:
        name = spec["name"]
        hw = hw_results["tests"].get(name)
        if hw is None or hw["status"] not in ("ok", "fault"):
            continue
        names, want = _expected(hw, spec)
        got = bench.get(name)
        if got is None:
            out[name] = {"status": "missing", "matched": 0, "total": len(names), "first_diff": None}
            continue
        if got["status"] != hw["status"]:
            out[name] = {"status": "status", "matched": 0, "total": len(names),
                         "first_diff": f"status: hw {hw['status']} {who} {got['status']}"}
            continue
        matched, total, first = 0, 0, None
        for i, (n, w) in enumerate(zip(names, want)):
            if CARRIED.match(n) or TIMING.search(n) or n == DMA_TICKS or _is_trace(spec):
                continue
            total += 1
            g = got["values"][i] if i < len(got["values"]) else None
            if g == w:
                matched += 1
            elif first is None:
                first = f"{n}: hw {w} {who} {g}"
        if hw["status"] == "ok" and (spec.get("kind") == "timing" or _is_trace(spec)):
            timing = _timing_diff(spec, hw, got["values"], who)
            if timing is not False:
                total += 1
                if timing is None:
                    matched += 1
                elif first is None:
                    first = timing
        if hw["status"] == "ok" and DMA_TICKS in names:
            total += 1
            ticks = _dma_ticks_diff(spec, hw, got["values"], who)
            if ticks is None:
                matched += 1
            elif first is None:
                first = ticks
        status = "timing" if total == 0 else "ok" if first is None else "diff"
        out[name] = {"status": status, "matched": matched, "total": total, "first_diff": first}
    return out


def summary(results, suite):
    """One line per group: tests matching / compared, and how the rest differ."""
    groups = {}
    for spec in suite["tests"]:
        r = results.get(spec["name"])
        if r is None:
            continue
        g = groups.setdefault(spec["group"], {})
        g[r["status"]] = g.get(r["status"], 0) + 1
    lines = []
    for group in sorted(groups):
        counts = groups[group]
        total = sum(counts.values())
        rest = ", ".join(f"{k} {v}" for k, v in sorted(counts.items()) if k != "ok")
        lines.append(f"T{group}: {counts.get('ok', 0)}/{total} match" + (f" ({rest})" if rest else ""))
    return lines


def run(mame, rompath, elf, suite_path, hw_path, out_dir, only=None,
        timeout_ms=DEFAULT_TIMEOUT_MS, seconds=600, log=False):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    suite = json.loads(Path(suite_path).read_text())
    tests = bench_tests(elf, suite, only, timeout_ms)
    hw = json.loads(Path(hw_path).read_text())
    for t in tests:
        t["pre"] = start_state(hw["tests"].get(t["name"]))
    data = out_dir / "bench_data.lua"
    write_lua_data(tests, data, dump_params(hw), picture(hw))
    lines = run_mame(mame, rompath, data.resolve(), (out_dir / "bench.txt").resolve(), seconds, log)
    bench = parse_output(lines)
    results = compare(bench, hw, suite)
    results = {k: v for k, v in results.items() if k in {t["name"] for t in tests}}
    (out_dir / "compare.json").write_text(json.dumps(results, indent=1, sort_keys=True) + "\n")
    return results, summary(results, suite)
