# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
"""MAME and Nuance against the player: the MAME bench's results (mame-bench)
and a run of the probe disc in Nuance, each compared with the same hardware
run, test by test. Where the two emulators disagree, the player says which
is right; where both are wrong, they may share a gap.
"""

import json
from collections import Counter
from pathlib import Path

from . import mamebench

STATUSES = ("ok", "diff", "status", "timing", "missing")


def nuance_bench(nuance_results, suite):
    """A Nuance run's results in the bench's form: each test's values as a
    list, in the order the suite names them."""
    out = {}
    for spec in suite["tests"]:
        t = nuance_results["tests"].get(spec["name"])
        if t is not None:
            out[spec["name"]] = {"status": t["status"],
                                 "values": [t["values"].get(n) for n in spec["values"]]}
    return out


def three_way(mame_cmp, nuance_cmp):
    """Rows of (test, MAME's status, Nuance's status, MAME's first
    difference, Nuance's), and how many tests have each pair of statuses."""
    rows = []
    for name in sorted(set(mame_cmp) | set(nuance_cmp)):
        m = mame_cmp.get(name, {"status": "missing", "first_diff": None})
        n = nuance_cmp.get(name, {"status": "missing", "first_diff": None})
        rows.append((name, m["status"], n["status"], m["first_diff"], n["first_diff"]))
    return rows, Counter((r[1], r[2]) for r in rows)


def report(rows, counts, title):
    """The comparison as Markdown: a table of the status pairs, then each
    test that MAME does not get right, then each that only Nuance gets
    wrong."""
    lines = [f"# {title}", "",
             "Each emulator compared with the player, test by test: `ok` matches, `diff` has a "
             "different value, `status` ended differently (a fault or not), `timing` has only "
             "timing values and the emulator gave no clock stamps, `missing` did not run.", "",
             "| Tests | MAME | Nuance |", "|---:|---|---|"]
    for (m, n), k in sorted(counts.items(), key=lambda x: (-x[1], x[0])):
        lines.append(f"| {k} | {m} | {n} |")
    lines += ["", "## Not right in MAME", "", "| Test | MAME | Nuance |", "|---|---|---|"]
    for name, m, n, md, nd in rows:
        if m not in ("ok", "missing"):
            lines.append(f"| `{name}` | {m}: {md or ''} | {n}: {nd or ''} |")
    lines += ["", "## Right in MAME, not in Nuance", "", "| Test | Nuance |", "|---|---|"]
    for name, m, n, md, nd in rows:
        if m == "ok" and n in ("diff", "status"):
            lines.append(f"| `{name}` | {n}: {nd or ''} |")
    return "\n".join(lines) + "\n"


def run(mame_compare, nuance_results, hw_path, suite_path, out_dir):
    suite = json.loads(Path(suite_path).read_text())
    hw = json.loads(Path(hw_path).read_text())
    mame_cmp = json.loads(Path(mame_compare).read_text())
    nuance_cmp = mamebench.compare(nuance_bench(nuance_results, suite), hw, suite, who="nuance")
    rows, counts = three_way(mame_cmp, nuance_cmp)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "three-way.json").write_text(json.dumps(
        [dict(zip(("test", "mame", "nuance", "mame_diff", "nuance_diff"), r)) for r in rows], indent=1))
    (out_dir / "report.md").write_text(report(rows, counts, "MAME and Nuance against the player"))
    return rows, counts
