# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from nuonprobe.suite import SuiteError, generate_json, generate_table, load_suite

SDK = Path(os.environ.get("NUON_SDK", Path.home() / "nuance-playtest" / "sdk" / "nuon-sdk"))
LLAMA = SDK / "vmlabs" / "bin" / "linux" / "llama"


def write(d, name, text):
    (Path(d) / name).write_text(text)


TWO = """
[[test]]
id = 1
name = "late"
group = 0
mpe = 1
entry = "_t_late"
kind = "identity"
risk = 5
values = ["a"]

[[test]]
id = 2
name = "early"
group = 1
mpe = "self"
entry = "_t_early"
kind = "timing"
risk = 0
values = ["t0", "t1"]
timeout_us = 500
"""


class SuiteTest(unittest.TestCase):
    def test_duplicate_id_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            write(d, "a.toml", TWO)
            write(d, "b.toml", TWO.replace('"late"', '"late2"').replace('"early"', '"early2"')
                  .replace("group = 1", "group = 2"))
            with self.assertRaises(SuiteError):
                load_suite(d)

    def test_unknown_kind_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            write(d, "a.toml", TWO.replace('"identity"', '"bogus"'))
            with self.assertRaises(SuiteError):
                load_suite(d)

    def test_full_id_has_group_in_top_byte(self):
        with tempfile.TemporaryDirectory() as d:
            write(d, "a.toml", TWO)
            ids = {t.name: t.full_id for t in load_suite(d).tests}
        self.assertEqual(ids, {"late": 0x00000001, "early": 0x01000002})

    def test_ordering_by_risk(self):
        with tempfile.TemporaryDirectory() as d:
            write(d, "a.toml", TWO)
            self.assertEqual([t.name for t in load_suite(d).ordered()], ["early", "late"])

    def test_hash_stable_across_key_order(self):
        reordered = TWO.replace('id = 1\nname = "late"', 'name = "late"\nid = 1')
        with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
            write(d1, "a.toml", TWO)
            write(d2, "a.toml", reordered)
            self.assertEqual(load_suite(d1).hash(), load_suite(d2).hash())

    def test_nuance_only_left_out_of_disc_build(self):
        text = TWO + '\n[[test]]\nid = 3\nname = "hang"\ngroup = 0\nmpe = 1\n' \
                     'entry = "_t_hang"\nkind = "functional"\nrisk = 9\nvalues = []\n' \
                     'nuance_only = true\n'
        with tempfile.TemporaryDirectory() as d:
            write(d, "a.toml", text)
            suite = load_suite(d)
            self.assertEqual(len(suite.ordered(nuance=False)), 2)
            self.assertEqual(len(suite.ordered(nuance=True)), 3)

    def test_player_only_kept_for_a_fixed_core_on_request(self):
        text = TWO + '\n[[test]]\nid = 3\nname = "crash"\ngroup = 0\nmpe = 1\n' \
                     'entry = "_t_crash"\nkind = "functional"\nrisk = 9\nvalues = []\n' \
                     'player_only = true\n'
        with tempfile.TemporaryDirectory() as d:
            write(d, "a.toml", text)
            suite = load_suite(d)
            self.assertEqual(len(suite.ordered(nuance=False)), 3)
            self.assertEqual(len(suite.ordered(nuance=True)), 2)
            suite.player_only_too = True
            self.assertEqual(len(suite.ordered(nuance=True)), 3)

    def test_json_lists_tests_and_hash(self):
        with tempfile.TemporaryDirectory() as d:
            write(d, "a.toml", TWO)
            suite = load_suite(d)
            out = Path(d) / "suite.json"
            generate_json(suite, out, nuance=False)
            data = json.loads(out.read_text())
        self.assertEqual(data["hash"], suite.hash(nuance=False))
        self.assertEqual([t["name"] for t in data["tests"]], ["early", "late"])
        self.assertEqual(data["tests"][0]["values"], ["t0", "t1"])

    @unittest.skipUnless(LLAMA.exists(), "VM Labs SDK not found")
    def test_generated_table_assembles(self):
        with tempfile.TemporaryDirectory() as d:
            write(d, "a.toml", TWO)
            out = Path(d) / "suite_table.s"
            generate_table(load_suite(d), out, nuance=False)
            env = dict(os.environ, VMLABS=str(SDK / "vmlabs"))
            proc = subprocess.run([str(LLAMA), "-fcoff", "-nologo", "-c", "-o",
                                   str(Path(d) / "t.o"), str(out)],
                                  capture_output=True, text=True, env=env)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
