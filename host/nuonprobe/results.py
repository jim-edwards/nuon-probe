# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
"""Decoded frames to the results JSON, and derived numbers."""

import json
from pathlib import Path

import struct

from .frames import DUMP_CHUNK, LOG, RESULT, RUN_END, RUN_HEADER

STATUS = {0: "ok", 1: "fault", 2: "skipped", 3: "timeout"}
# What a test that faulted or timed out reports instead of its values
# (from disc 1.1), or a dump after its values (from disc 1.3): where its
# MPE stopped.
FAULT_VALUES = ["excepsrc", "pcexec", "pcfetch"]


def build(frames, suite):
    """frames: decoded Frames from one run; suite: the loaded suite.json."""
    by_id = {t["full_id"]: t for t in suite["tests"]}
    r = {"player": "DVD-N501", "chip": "Aries 2 (MMP-L3C)", "tests": {}, "log": []}
    for f in frames:
        if f.type == RUN_HEADER and len(f.payload) >= 4:
            r["disc_version"], r["boot_nonce"], r["suite_hash"], r["sample_rate"] = f.payload[:4]
            r["suite_matches"] = f.payload[2] == suite["hash"]
        elif f.type == RESULT and len(f.payload) >= 3:
            full_id, status, elapsed, values = f.payload[0], f.payload[1], f.payload[2], f.payload[3:]
            test = by_id.get(full_id)
            if test:
                name, names = test["name"], test["values"]
            else:
                name, names = f"unknown_{full_id:08x}", []
            failed = STATUS.get(status) in ("fault", "timeout")
            if failed and (not test or test.get("kind") != "dump"):
                names = FAULT_VALUES
            elif failed and len(values) > len(names):
                names = names + FAULT_VALUES
            names = names + [f"v{i}" for i in range(len(names), len(values))]
            named = dict(zip(names, values))
            r["tests"][name] = {"id": full_id,
                                "status": STATUS.get(status, f"status_{status}"),
                                "elapsed_us": elapsed,
                                "values": named,
                                "derived": {} if failed else _derive(test, named)}
        elif f.type == LOG:
            text = struct.pack(f">{len(f.payload)}I", *f.payload)
            r["log"].append(text.rstrip(b"\0").decode("ascii", "replace"))
        elif f.type == RUN_END and len(f.payload) >= 2:
            r["run_end"] = {"sent": f.payload[0], "skipped": f.payload[1]}
    r["summary"] = summarize_cache(r["tests"])
    r["dumps"] = {name: {k: v for k, v in d.items() if k != "data"}
                  for name, d in _collect_dumps(frames, suite).items()}
    return r


def _collect_dumps(frames, suite):
    """DUMP_CHUNK frames by test: the bytes (gaps zero-filled) and the
    covered byte ranges."""
    names = {t["full_id"]: t["name"] for t in suite["tests"]}
    chunks = {}
    for f in frames:
        if f.type == DUMP_CHUNK and len(f.payload) >= 2:
            full_id, offset, words = f.payload[0], f.payload[1], f.payload[2:]
            data = struct.pack(f">{len(words)}I", *words)
            chunks.setdefault(full_id, {})[offset] = data
    out = {}
    for full_id, parts in chunks.items():
        name = names.get(full_id, f"unknown_{full_id:08x}")
        end = max(o + len(d) for o, d in parts.items())
        buf = bytearray(end)
        ranges = []
        for o in sorted(parts):
            d = parts[o]
            buf[o:o + len(d)] = d
            if ranges and ranges[-1][1] >= o:
                ranges[-1][1] = max(ranges[-1][1], o + len(d))
            else:
                ranges.append([o, o + len(d)])
        out[name] = {"bytes": end, "covered": ranges, "data": bytes(buf)}
    return out


def reassemble_dumps(frames, suite, run_dir):
    """Write dumps/<test>.bin under run_dir; return their coverage."""
    out = {}
    dump_dir = Path(run_dir) / "dumps"
    for name, d in _collect_dumps(frames, suite).items():
        dump_dir.mkdir(parents=True, exist_ok=True)
        path = dump_dir / f"{name}.bin"
        path.write_bytes(d["data"])
        out[name] = {"file": str(path.relative_to(run_dir)), "bytes": d["bytes"],
                     "covered": d["covered"]}
    return out


def _derive(test, values):
    if not test or len(values) < len(test["values"]):
        return {}
    if test.get("entry") == "_t_timebase":
        return derive_t1(values)
    params = test.get("params", {})
    if test.get("entry", "").startswith("_t4_trace_"):
        return derive_trace(values, params["pattern"])
    if test.get("kind") == "timing" and "repeat" in params:
        d = derive_timing(values, params["repeat"], params["loops"], params["packets"])
        if "longs" in params and d["cycles_per_group"]:
            d.update(derive_dma_rate(d["cycles_per_group"], params["longs"]))
        return d
    return {}


def save(r, run_dir):
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "results.json").write_text(json.dumps(r, indent=1, sort_keys=True) + "\n")


NO_REPLY = 0xFFFFFFFF

# NTSC video timing from the manual's recommended settings: 3432 54 MHz cycles
# per line, 525 lines before the vertical counter wraps.
NTSC_HLEN, NTSC_VLEN = 3432, 525


def _stamp_ticks(v, prefix, hlen):
    """A VDG timestamp in 54 MHz ticks within the counter's wrap, or None."""
    vcnt, hcnt, vcnt2 = v[f"{prefix}_vcnt"], v[f"{prefix}_hcnt"], v[f"{prefix}_vcnt2"]
    if NO_REPLY in (vcnt, hcnt, vcnt2):
        return None
    # If the line changed between the two vertical reads, a small hcnt
    # belongs to the later line.
    line = vcnt if vcnt == vcnt2 or hcnt >= hlen // 2 else vcnt2
    return line * hlen + hcnt


def _vdg_delta(v, a, b, hlen, vlen):
    ta, tb = _stamp_ticks(v, a, hlen), _stamp_ticks(v, b, hlen)
    if ta is None or tb is None:
        return None
    return (tb - ta) % (hlen * vlen)


def derive_t1(values, hlen=NTSC_HLEN, vlen=NTSC_VLEN):
    """Timebase numbers from the T1 test's four stamps (a, b back to back;
    c, d around the loop). Timers count down."""
    loop = _vdg_delta(values, "c", "d", hlen, vlen)
    t_c, t_d = values["c_timer1"], values["d_timer1"]
    timer_delta = None if NO_REPLY in (t_c, t_d) else t_c - t_d
    per_us = loop / timer_delta if loop is not None and timer_delta and timer_delta > 0 else None
    return {"read_cost_vdg_ticks": _vdg_delta(values, "a", "b", hlen, vlen),
            "loop_vdg_ticks": loop,
            "loop_timer1_ticks": timer_delta,
            "vdg_ticks_per_timer1_us": per_us}



def derive_timing(values, repeat, loops, packets):
    """Cycles per packet group from a T2/T3 test: the body loop minus the
    empty loop, over repeat * loops groups. The video counter gives 54 MHz
    cycles; timer1 (microseconds) is a coarser check."""
    groups = repeat * loops
    body = _vdg_delta(values, "body_a", "body_b", NTSC_HLEN, NTSC_VLEN)
    over = _vdg_delta(values, "over_a", "over_b", NTSC_HLEN, NTSC_VLEN)
    out = {"cycles_per_group": None, "cycles_per_packet": None, "cycles_per_group_timer": None}
    if body is not None and over is not None:
        group = (body - over) / groups
        out["cycles_per_group"] = round(group, 2)
        out["cycles_per_packet"] = round(group / packets, 2)
    t = [values[f"{s}_timer1"] for s in ("body_a", "body_b", "over_a", "over_b")]
    if NO_REPLY not in t:
        us = (t[0] - t[1]) - (t[2] - t[3])
        out["cycles_per_group_timer"] = round(us * 54 / groups, 2)
    return out


# A trace step longer than this missed the cache: a hit is about 49 ticks
# (mostly the counter's read), a miss about 95.
TRACE_MISS_TICKS = 70


def derive_trace(values, pattern, hlen=NTSC_HLEN):
    """Which loads of a cache trace test missed ('h' or 'm', both passes),
    the median ticks of a hit step and the quickest miss step: something
    else on the bus holds some misses up, by up to 20 ticks on the player.
    The stamps are hcnt alone, each step well under a line."""
    names = [f"pass{p}_{i}{line}" for p in range(2) for i, line in enumerate(pattern)] + ["end"]
    stamps = [values[n] for n in names]
    if NO_REPLY in stamps:
        return {}
    steps = [(b - a) % hlen for a, b in zip(stamps, stamps[1:])]
    kinds = "".join("m" if s > TRACE_MISS_TICKS else "h" for s in steps)
    hits = sorted(s for s, k in zip(steps, kinds) if k == "h")
    misses = [s for s, k in zip(steps, kinds) if k == "m"]
    return {"trace_misses": kinds,
            "trace_hit_ticks": hits[len(hits) // 2] if hits else None,
            "trace_miss_ticks": min(misses) if misses else None}


def derive_dma_rate(cycles_per_dma, longs):
    return {"cycles_per_dma": cycles_per_dma,
            "bytes_per_cycle": round(longs * 4 / cycles_per_dma, 3)}


def _median(xs):
    xs = sorted(xs)
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def derive_cache(small, big):
    """small, big: {stride: cycles per load} for a region that stays cached
    and one that does not. A miss costs about the same once the stride
    reaches the line size, so the line is the first stride on that plateau."""
    top = max(big.values())
    line = min(s for s, c in big.items() if c >= 0.95 * top)
    plateau = [c for s, c in big.items() if s >= line]
    return {"hit": _median(list(small.values())), "miss": _median(plateau),
            "line_bytes": line}


def summarize_cache(tests):
    """derive_cache for each bus swept by T4, from the test names
    <bus>_r<region>_s<stride>_mpe0."""
    sweeps = {}
    for name, t in tests.items():
        parts = name.split("_")
        if len(parts) < 4 or not parts[-3].startswith("r") or not parts[-2].startswith("s"):
            continue
        cpp = t.get("derived", {}).get("cycles_per_group")
        if cpp is None:
            continue
        try:
            region, stride = int(parts[-3][1:]), int(parts[-2][1:])
        except ValueError:
            continue
        sweeps.setdefault("_".join(parts[:-3]), {}).setdefault(region, {})[stride] = cpp
    out = {}
    for bus, regions in sweeps.items():
        if len(regions) == 2:
            small, big = (regions[r] for r in sorted(regions))
            out[f"cache_{bus}"] = derive_cache(small, big)
    return out
