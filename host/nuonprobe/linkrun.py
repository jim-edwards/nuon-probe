# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
"""Running the link build of the probe on a player through nuon-llvm's
debugger, and reading its results back.

nuondbg loads build/link/probe.elf, runs it until main returns, and saves
probe_link (out_link.h). That says where the frames are in the player's
memory; nuondbg reads them, and they decode like a capture's.
"""

import os
import re
import struct
import subprocess
from pathlib import Path

from .frames import FrameDecoder

MAGIC = 0x4E504C4B  # "NPLK"
RUNNING, DONE = 1, 2
INFO_FIELDS = ("magic", "state", "log", "words", "capacity", "lost")
INFO_BYTES = 4 * len(INFO_FIELDS)

NUON_LLVM = Path(os.environ.get("NUON_LLVM", Path.home() / "nuon-llvm"))
NUONDBG = NUON_LLVM / "debugger" / "host" / "nuondbg.py"


class LinkRunError(Exception):
    pass


def parse_info(data):
    if len(data) < INFO_BYTES:
        raise LinkRunError(f"probe_link: {len(data)} bytes")
    info = dict(zip(INFO_FIELDS, struct.unpack(f">{len(INFO_FIELDS)}I", data[:INFO_BYTES])))
    if info["magic"] != MAGIC:
        raise LinkRunError(f"probe_link: magic {info['magic']:08x}")
    return info


def parse_read(text):
    """nuondbg read's hex lines ("addr  b0 b1 ...") to bytes."""
    out = bytearray()
    for line in text.splitlines():
        m = re.match(r"^[0-9a-f]{8}  ((?:[0-9a-f]{2} ?)+)$", line.strip())
        if m:
            out += bytes.fromhex(m.group(1))
    return bytes(out)


def words(data):
    n = len(data) // 4
    return list(struct.unpack(f">{n}I", data[:4 * n]))


def _nuondbg(args, env, timeout):
    return subprocess.run(["python3", str(NUONDBG), *args], env=env, timeout=timeout,
                          capture_output=True, text=True)


def run(elf, run_dir, timeout=1800, tools=None):
    """Load and run the probe; save link.bin (the frame words) and
    nuondbg.log under run_dir. Returns the probe_link fields."""
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    if tools:
        env["PATH"] = f"{tools}:{env['PATH']}"
    info_path = run_dir / "probe_link.bin"
    r = _nuondbg(["run", str(elf), "--timeout", str(timeout),
                  "--dump", f"probe_link:{INFO_BYTES}:{info_path}"], env, timeout + 600)
    (run_dir / "nuondbg.log").write_text(r.stdout + r.stderr)
    if not info_path.exists():
        raise LinkRunError(f"nuondbg run failed (exit {r.returncode}): {r.stderr.strip()}")
    info = parse_info(info_path.read_bytes())
    if info["state"] != DONE:
        raise LinkRunError(f"the probe did not finish: {info}; see nuondbg.log")
    data = b""
    if info["words"]:
        r = _nuondbg(["read", f"{info['log']:08x}", str(4 * info["words"])], env, 3600)
        data = parse_read(r.stdout)
        if len(data) != 4 * info["words"]:
            raise LinkRunError(f"read {len(data)} of {4 * info['words']} bytes: {r.stderr.strip()}")
    (run_dir / "link.bin").write_bytes(data)
    return info


def frames_from_log(path):
    return FrameDecoder().feed(words(Path(path).read_bytes()))
