# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
"""Decoded frames to the results JSON, and derived numbers."""

import json
from pathlib import Path

from .frames import RESULT, RUN_END, RUN_HEADER

STATUS = {0: "ok", 1: "fault", 2: "skipped", 3: "timeout"}


def build(frames, suite):
    """frames: decoded Frames from one run; suite: the loaded suite.json."""
    by_id = {t["full_id"]: t for t in suite["tests"]}
    r = {"player": "DVD-N501", "chip": "Aries 2 (MMP-L3C)", "tests": {}}
    for f in frames:
        if f.type == RUN_HEADER and len(f.payload) >= 4:
            r["disc_version"], r["boot_nonce"], r["suite_hash"], r["sample_rate"] = f.payload[:4]
            r["suite_matches"] = f.payload[2] == suite["hash"]
        elif f.type == RESULT and len(f.payload) >= 2:
            full_id, status, values = f.payload[0], f.payload[1], f.payload[2:]
            test = by_id.get(full_id)
            if test:
                name, names = test["name"], test["values"]
            else:
                name, names = f"unknown_{full_id:08x}", []
            names = names + [f"v{i}" for i in range(len(names), len(values))]
            r["tests"][name] = {"id": full_id,
                                "status": STATUS.get(status, f"status_{status}"),
                                "values": dict(zip(names, values)),
                                "derived": _derive(test, dict(zip(names, values)))}
        elif f.type == RUN_END and len(f.payload) >= 2:
            r["run_end"] = {"sent": f.payload[0], "skipped": f.payload[1]}
    return r


def _derive(test, values):
    derive = DERIVERS.get(test.get("entry")) if test else None
    if derive is None or len(values) < len(test["values"]):
        return {}
    return derive(values)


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


DERIVERS = {"_t_timebase": derive_t1}
