# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
"""Test definitions (suite/*.toml) and the table the disc runs from.

Each [[test]] has:

    id          index within its group (0-65535)
    name        unique name
    group       0-9 (T0-T9); the full id is group << 24 | id
    mpe         0-3, or "self" to run as a function on the main MPE
    entry       assembly label; MPE tests also need <entry>_end
    kind        identity, timing, functional, dump or quiet (functional, with
                the runner off the buses while it runs)
    risk        0 (safest) to 9; the suite runs in order of risk
    values      names of the 32-bit values the test reports, in order
    params      optional table, for the host and generators
    timeout_us  optional, default 2,000,000
    expect_fault   optional: in Nuance this test is expected to fault
    nuance_only    optional: left out of the burned disc
    player_only    optional: left out of the emulator build (it crashes Nuance)
    on_request     optional: left out unless named by --only (it may hang the
                   player)
    partner_mpe, partner_entry
                optional: another MPE test started first and stopped after
"""

import json
import re
import tomllib
import zlib
from dataclasses import asdict, dataclass, field
from pathlib import Path

KINDS = ("identity", "timing", "functional", "dump", "quiet")
SELF = 0xFF
DEFAULT_TIMEOUT_US = 2_000_000


class SuiteError(Exception):
    pass


@dataclass
class Test:
    id: int
    name: str
    group: int
    mpe: object
    entry: str
    kind: str
    risk: int
    values: list
    params: dict = field(default_factory=dict)
    timeout_us: int = DEFAULT_TIMEOUT_US
    expect_fault: bool = False
    nuance_only: bool = False
    player_only: bool = False
    on_request: bool = False
    partner_mpe: object = None
    partner_entry: str = ""
    source: str = ""

    @property
    def full_id(self):
        return self.group << 24 | self.id

    @property
    def mpe_code(self):
        return SELF if self.mpe == "self" else self.mpe

    def canonical(self):
        d = asdict(self)
        del d["source"]
        d["full_id"] = self.full_id
        return d


def _check(t, where):
    if t.kind not in KINDS:
        raise SuiteError(f"{where}: {t.name}: unknown kind {t.kind!r}")
    if not 0 <= t.group <= 9:
        raise SuiteError(f"{where}: {t.name}: group must be 0-9")
    if not 0 <= t.id <= 0xFFFF:
        raise SuiteError(f"{where}: {t.name}: id must be 0-65535")
    if t.mpe != "self" and t.mpe not in (0, 1, 2, 3):
        raise SuiteError(f"{where}: {t.name}: mpe must be 0-3 or \"self\"")
    if not 0 <= t.risk <= 9:
        raise SuiteError(f"{where}: {t.name}: risk must be 0-9")
    if (t.partner_mpe is None) != (not t.partner_entry):
        raise SuiteError(f"{where}: {t.name}: partner_mpe and partner_entry go together")
    if t.partner_mpe is not None and (t.partner_mpe not in (0, 1, 2) or t.partner_mpe == t.mpe):
        raise SuiteError(f"{where}: {t.name}: partner_mpe must be another of MPEs 0-2")


class Suite:
    def __init__(self, tests):
        self.tests = tests
        # an emulator build with the player_only tests, for a fixed core
        self.player_only_too = False
        # a pattern: build only the tests whose names match, on_request or not
        self.only = None

    def ordered(self, nuance=False):
        tests = [t for t in self.tests
                 if (t.player_only and (not nuance or self.player_only_too))
                 or (not t.player_only and (nuance or not t.nuance_only))]
        if self.only:
            tests = [t for t in tests if re.search(self.only, t.name)]
        else:
            tests = [t for t in tests if not t.on_request]
        return sorted(tests, key=lambda t: (t.risk, t.group, t.id))

    def hash(self, nuance=False):
        text = json.dumps([t.canonical() for t in self.ordered(nuance)],
                          sort_keys=True, separators=(",", ":"))
        return zlib.crc32(text.encode())


def load_suite(directory, extra=()):
    """Tests from directory/*.toml, plus generated ones from the extra dirs."""
    tests, ids, names = [], set(), set()
    paths = sorted(Path(directory).glob("*.toml"))
    for d in extra:
        paths += sorted(Path(d).glob("*.toml"))
    for path in paths:
        with open(path, "rb") as f:
            data = tomllib.load(f)
        for raw in data.get("test", []):
            try:
                t = Test(**raw, source=path.name)
            except TypeError as e:
                raise SuiteError(f"{path.name}: {e}") from None
            _check(t, path.name)
            if t.full_id in ids:
                raise SuiteError(f"{path.name}: {t.name}: duplicate id {t.full_id:#010x}")
            if t.name in names:
                raise SuiteError(f"{path.name}: duplicate name {t.name}")
            ids.add(t.full_id)
            names.add(t.name)
            tests.append(t)
    return Suite(tests)


def generate_table(suite, out, nuance=False):
    """Assembly for the disc: _suite_count, _suite_hash and _suite_table.

    Each table entry is ten words: full id, entry, end (0 for "self"),
    mpe (255 for "self"), number of values, kind index, timeout in us,
    partner mpe (255 for none), partner entry and end (0 for none).
    """
    tests = suite.ordered(nuance)
    labels = []
    for t in tests:
        labels.append(t.entry)
        if t.mpe != "self":
            labels.append(t.entry + "_end")
        if t.partner_entry:
            labels += [t.partner_entry, t.partner_entry + "_end"]
    lines = ["; Generated by host/nuonprobe/suite.py from suite/*.toml. Do not edit.",
             "\t.data", "\t.alignlog 2",
             "\t.export _suite_count, _suite_hash, _suite_table"]
    for label in sorted(set(labels)):
        lines.append(f"\t.import {label}")
    lines += ["_suite_count:", f"\t.dc.s {len(tests)}",
              "_suite_hash:", f"\t.dc.s {suite.hash(nuance)}",
              "_suite_table:"]
    for t in tests:
        end = "0" if t.mpe == "self" else t.entry + "_end"
        lines.append(f"\t; {t.name}")
        partner = (f"{t.partner_mpe}, {t.partner_entry}, {t.partner_entry}_end"
                   if t.partner_entry else f"{SELF}, 0, 0")
        lines.append(f"\t.dc.s {t.full_id}, {t.entry}, {end}, {t.mpe_code}, "
                     f"{len(t.values)}, {KINDS.index(t.kind)}, {t.timeout_us}, {partner}")
    Path(out).write_text("\n".join(lines) + "\n")


def generate_json(suite, out, nuance=False):
    data = {"hash": suite.hash(nuance),
            "tests": [t.canonical() for t in suite.ordered(nuance)]}
    Path(out).write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")


def main(argv=None):
    import argparse
    p = argparse.ArgumentParser(description="Generate the probe's suite table")
    p.add_argument("suite_dir")
    p.add_argument("table_s")
    p.add_argument("suite_json")
    p.add_argument("--nuance", action="store_true", help="include nuance_only tests")
    p.add_argument("--extra", action="append", default=[], help="directory of generated tests")
    p.add_argument("--player-only-too", action="store_true",
                   help="with --nuance, keep the player_only tests too")
    p.add_argument("--only", help="build only the tests whose names match this pattern")
    args = p.parse_args(argv)
    suite = load_suite(args.suite_dir, args.extra)
    suite.player_only_too = args.player_only_too
    suite.only = args.only
    generate_table(suite, args.table_s, args.nuance)
    generate_json(suite, args.suite_json, args.nuance)


if __name__ == "__main__":
    main()
