# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
"""Running the probe in the Nuance emulator, as a stand-in for the player."""

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NUANCE_DIR = Path(os.environ.get("NUANCE_DIR", Path.home() / "NuanceResurrection"))
CLI = NUANCE_DIR / "build-testing" / "nuance-cli"
RUNNER = NUANCE_DIR / "build-port" / "nuance-libretro-runner"
CORE = NUANCE_DIR / "build-port-libretro" / "nuance_libretro.so"


def runner_available():
    return RUNNER.exists() and CORE.exists()


def cli_available():
    return CLI.exists()


def probe_version():
    text = (ROOT / "probe" / "src" / "version.h").read_text()
    return int(re.search(r"#define PROBE_VERSION (0x[0-9A-Fa-f]+)", text).group(1), 16)


def _runner_fast():
    """Newer runners pace retro_run to the core's frame rate unless given
    --fast; the probe wants its results as soon as the core can make them."""
    out = subprocess.run([str(RUNNER), "--help"], capture_output=True, text=True)
    return ["--fast"] if "--fast" in out.stdout + out.stderr else []


def run_audio(cof, frames, wav_out, timeout=300, core=None):
    """Run the disc in the libretro core and save its audio."""
    wav_out = Path(wav_out).resolve()
    with tempfile.TemporaryDirectory() as shots:
        subprocess.run([str(RUNNER), *_runner_fast(), "--frames", str(frames),
                        "--wav", str(wav_out), "--out", shots, "--timeout", str(timeout),
                        str(core or CORE), str(Path(cof).resolve())],
                       check=True, capture_output=True)
    return wav_out


def run_shot(cof, frames, png_out, timeout=300):
    """Run the disc in nuance-cli and save the screen at the given frame."""
    png_out = Path(png_out)
    with tempfile.TemporaryDirectory() as out:
        subprocess.run([str(CLI), "--frames", str(frames), "--shot-every", str(frames),
                        "--out", out, "--timeout", str(timeout), str(cof)],
                       check=True, capture_output=True)
        shutil.copy(Path(out) / f"frame_{frames:06d}.png", png_out)
    return png_out


def run_shots(cof, frames, every, out_dir, timeout=300):
    """Run the disc in nuance-cli, saving the screen every few frames."""
    out_dir = Path(out_dir)
    subprocess.run([str(CLI), "--frames", str(frames), "--shot-every", str(every),
                    "--out", str(out_dir), "--timeout", str(timeout), str(cof)],
                   check=True, capture_output=True)
    return sorted(out_dir.glob("frame_*.png"))


def full_run(frames=14000, timeout=1200):
    """The Nuance build's whole suite, decoded to results. The audio is kept
    next to the disc and reused until the disc is rebuilt, so several test
    files can share one two-minute run."""
    import json
    from . import results
    from .frames import FrameDecoder
    from .pcm import words_from_wav

    build = ROOT / "build" / "nuance"
    disc, wav = build / "NUON.CD", build / "run.wav"
    if not wav.exists() or wav.stat().st_mtime < disc.stat().st_mtime:
        run_audio(disc, frames, wav, timeout)
    suite = json.loads((build / "suite.json").read_text())
    return results.build(FrameDecoder().feed(words_from_wav(wav)), suite)
