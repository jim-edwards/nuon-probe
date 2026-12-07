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
                                "derived": {}}
        elif f.type == RUN_END and len(f.payload) >= 2:
            r["run_end"] = {"sent": f.payload[0], "skipped": f.payload[1]}
    return r


def save(r, run_dir):
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "results.json").write_text(json.dumps(r, indent=1, sort_keys=True) + "\n")
