# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
"""python3 -m nuonprobe capture | link-run | decode | compare | mame-bench | emu-compare

capture   record S/PDIF and component video from the player into a run dir
link-run  run the link build on a player through the debugger, then decode
decode    turn a run dir's captures into results.json and dumps/
compare   list the tests whose results differ between two runs
mame-bench  run the link build's MPE tests in MAME and compare them with a run
emu-compare  compare MAME (a mame-bench run) and Nuance (the disc) with a run, test by test
"""

import argparse
import datetime
import json
import shlex
import subprocess
import sys
import time
import tomllib
from pathlib import Path

from . import emucompare, linkrun, mamebench, nuance, results
from .frames import CHANNEL_TEST, RESULT, FrameDecoder, channel_pattern
from .pcm import check_channel, iter_words, swap_words
from .video import decode_frames_from_video, pages_to_words

ROOT = Path(__file__).resolve().parents[2]


def load_lab(path):
    with open(path, "rb") as f:
        return tomllib.load(f)


def capture(lab, out, seconds, power_cycle=False):
    out.mkdir(parents=True, exist_ok=True)
    power = lab.get("power", {})
    if power_cycle and power.get("off"):
        subprocess.run(power["off"], shell=True, check=True)
        time.sleep(power.get("off_seconds", 5))
    audio = lab["audio"]
    video = lab.get("video", {})
    procs = [subprocess.Popen(
        ["arecord", "-D", audio["device"], "-f", "S16_LE", "-c", "2",
         "-r", str(audio.get("rate", 48000)), "-t", "raw", "-d", str(seconds),
         str(out / "spdif.raw")])]
    if video.get("device"):
        # preview.jpg is the screen as of the last second or so: the capture
        # holds the video device, so nothing else can show the player.
        procs.append(subprocess.Popen(
            ["ffmpeg", "-v", "error", "-y", "-f", "v4l2", *shlex.split(video.get("input_args", "")),
             "-i", video["device"], "-t", str(seconds), "-c:v", "ffv1", str(out / "video.mkv"),
             "-t", str(seconds), "-vf", "fps=1", "-update", "1", "-q:v", "3",
             str(out / "preview.jpg")]))
        print(f"live preview: {out / 'preview.jpg'}", flush=True)
    if power_cycle and power.get("on"):
        subprocess.run(power["on"], shell=True, check=True)
    for p in procs:
        p.wait()


def _audio_path(run_dir):
    for name in ("spdif.raw", "spdif.wav"):
        if (run_dir / name).exists():
            return run_dir / name
    return None


def _decode_audio(path, chunk_words, swapped=False):
    dec, frames = FrameDecoder(), []
    for words in iter_words(path, chunk_words):
        frames += dec.feed(swap_words(words) if swapped else words)
    return frames


def _audio(path, chunk_words):
    """Frames from the S/PDIF capture, and what the channel looked like.
    CRC-valid frames show the channel is exact even if the channel test at
    boot was missed (a late start, or a receiver still locking)."""
    info = {"spdif": "not_exact", "spdif_swapped": False}
    for swapped in (False, True):
        frames = _decode_audio(path, chunk_words, swapped)
        if frames:
            seen = any(f.type == CHANNEL_TEST and f.payload == channel_pattern() for f in frames)
            info.update(spdif="exact", spdif_swapped=swapped,
                        spdif_reason="channel test seen" if seen else
                        "channel test not seen; CRC-valid frames decoded")
            return frames, info
    first = next(iter_words(path, 1 << 21), [])
    info["spdif_reason"] = check_channel(first).reason
    return [], info


def _results_payloads(frames):
    return [tuple(f.payload) for f in frames if f.type == RESULT]


def decode(run_dir, suite, chunk_words=1 << 20):
    """Both captures to one results dict; dumps are written under run_dir."""
    run_dir = Path(run_dir)
    if (run_dir / "link.bin").exists():
        return _decode_link(run_dir, suite)
    channel = {"spdif": "absent", "video": "absent"}
    audio_frames = video_frames = []
    audio = _audio_path(run_dir)
    if audio is not None:
        audio_frames, info = _audio(audio, chunk_words)
        channel.update(info)
    if (run_dir / "video.mkv").exists():
        pages = decode_frames_from_video(run_dir / "video.mkv")
        if pages:
            channel["video"] = "ok"
            video_frames = FrameDecoder().feed(pages_to_words(pages))
    frames = audio_frames or video_frames
    r = results.build(frames, suite)
    r["run_id"] = run_dir.name
    r["captured"] = datetime.datetime.fromtimestamp(
        max((p.stat().st_mtime for p in run_dir.iterdir()), default=time.time())).isoformat()
    r["channel"] = channel
    r["from"] = "spdif" if audio_frames else ("video" if video_frames else "nothing")
    if audio_frames and video_frames:
        # every result the screen showed must match the audio
        audio = set(_results_payloads(audio_frames))
        r["video_agrees"] = all(p in audio for p in _results_payloads(video_frames))
    r["dumps"] = results.reassemble_dumps(frames, suite, run_dir)
    results.save(r, run_dir)
    return r


def _decode_link(run_dir, suite):
    """A link run's frames, read from the player's memory."""
    frames = linkrun.frames_from_log(run_dir / "link.bin")
    r = results.build(frames, suite)
    r["run_id"] = run_dir.name
    r["captured"] = datetime.datetime.fromtimestamp(
        (run_dir / "link.bin").stat().st_mtime).isoformat()
    r["channel"] = {"link": "ok"}
    r["from"] = "link"
    r["dumps"] = results.reassemble_dumps(frames, suite, run_dir)
    results.save(r, run_dir)
    return r


def compare(a, b):
    """Tests whose status or values differ, with derived numbers side by side."""
    out = []
    for name in sorted(set(a["tests"]) | set(b["tests"])):
        ta, tb = a["tests"].get(name), b["tests"].get(name)
        if ta and tb and ta["status"] == tb["status"] and ta["values"] == tb["values"]:
            continue
        out.append({"name": name,
                    "a": ta and {"status": ta["status"], "derived": ta["derived"]},
                    "b": tb and {"status": tb["status"], "derived": tb["derived"]}})
    return out


def _summary(r):
    statuses = {}
    for t in r["tests"].values():
        statuses[t["status"]] = statuses.get(t["status"], 0) + 1
    lines = [f"run {r['run_id']}: channel {r['channel']}, results from {r['from']}",
             f"tests: {statuses}", f"run end: {r.get('run_end')}",
             f"dumps: {', '.join(f'{k} {v['bytes']} bytes' for k, v in r['dumps'].items())}"]
    return "\n".join(lines)


def main(argv=None):
    p = argparse.ArgumentParser(prog="python3 -m nuonprobe", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("capture", help="record a run from the player")
    c.add_argument("--out", required=True, type=Path)
    c.add_argument("--seconds", type=int, default=600)
    c.add_argument("--lab", type=Path, default=ROOT / "lab.toml")
    c.add_argument("--power-cycle", action="store_true")
    d = sub.add_parser("decode", help="decode a run directory")
    d.add_argument("run_dir", type=Path)
    d.add_argument("--suite", type=Path, default=ROOT / "build" / "suite.json")
    lr = sub.add_parser("link-run", help="run the link build through the debugger")
    lr.add_argument("--out", required=True, type=Path)
    lr.add_argument("--elf", type=Path, default=ROOT / "build" / "link" / "probe.elf")
    lr.add_argument("--suite", type=Path, default=ROOT / "build" / "link" / "suite.json")
    lr.add_argument("--timeout", type=int, default=1800)
    lr.add_argument("--tools", help="a directory with nuon-llvm's llvm-mc, for nuondbg")
    m = sub.add_parser("compare", help="compare two decoded runs")
    m.add_argument("a", type=Path)
    m.add_argument("b", type=Path)
    mb = sub.add_parser("mame-bench", help="run the MPE tests in MAME, compare with a run")
    mb.add_argument("--mame", type=Path, default=Path.home() / "sand" / "mame" / "n501")
    mb.add_argument("--rompath", type=Path, default=Path.home() / "sand" / "nuon" / "roms")
    mb.add_argument("--elf", type=Path, default=ROOT / "build" / "link" / "probe.elf")
    mb.add_argument("--suite", type=Path, default=ROOT / "build" / "link" / "suite.json")
    mb.add_argument("--hw", type=Path,
                    default=ROOT / "docs" / "results" / "2026-12-15-n501-run12.json")
    mb.add_argument("--only", help="a regex: run only the tests whose names match")
    mb.add_argument("--out", type=Path, default=ROOT / "results" / "mame-bench")
    mb.add_argument("--timeout-ms", type=int, default=mamebench.DEFAULT_TIMEOUT_MS,
                    help="emulated time a test may take, at most")
    mb.add_argument("--seconds", type=int, default=1200, help="wall-clock limit for MAME")
    mb.add_argument("--log", action="store_true", help="pass -log to MAME (error.log)")
    ec = sub.add_parser("emu-compare", help="compare MAME and Nuance with a run, test by test")
    ec.add_argument("--mame-bench", type=Path, default=ROOT / "results" / "mame-bench",
                    help="a mame-bench output directory")
    ec.add_argument("--nuance", type=Path,
                    help="a Nuance run's results.json (default: run the disc in Nuance)")
    ec.add_argument("--hw", type=Path,
                    default=ROOT / "docs" / "results" / "2026-12-15-n501-run12.json")
    ec.add_argument("--suite", type=Path, default=ROOT / "build" / "link" / "suite.json")
    ec.add_argument("--out", type=Path, default=ROOT / "results" / "emu-compare")
    args = p.parse_args(argv)

    if args.cmd == "capture":
        capture(load_lab(args.lab), args.out, args.seconds, args.power_cycle)
    elif args.cmd == "link-run":
        info = linkrun.run(args.elf, args.out, args.timeout, args.tools)
        print(f"probe_link: {info['words']} words at {info['log']:08x}, {info['lost']} lost")
        r = decode(args.out, json.loads(args.suite.read_text()))
        summary = _summary(r)
        (Path(args.out) / "summary.txt").write_text(summary + "\n")
        print(summary)
    elif args.cmd == "decode":
        r = decode(args.run_dir, json.loads(args.suite.read_text()))
        summary = _summary(r)
        (Path(args.run_dir) / "summary.txt").write_text(summary + "\n")
        print(summary)
    elif args.cmd == "compare":
        def load(path):
            path = path / "results.json" if path.is_dir() else path
            return json.loads(path.read_text())
        for diff in compare(load(args.a), load(args.b)):
            print(f"{diff['name']}:\n  a: {diff['a']}\n  b: {diff['b']}")
    elif args.cmd == "mame-bench":
        res, lines = mamebench.run(args.mame, args.rompath, args.elf, args.suite, args.hw,
                                   args.out, args.only, args.timeout_ms, args.seconds, args.log)
        for name, r in sorted(res.items()):
            if r["status"] != "ok":
                print(f"{name}: {r['status']} {r['matched']}/{r['total']} {r['first_diff'] or ''}")
        print("\n".join(lines))
    elif args.cmd == "emu-compare":
        if args.nuance:
            nres = json.loads(args.nuance.read_text())
        else:
            nres = nuance.full_run()
            results.save(nres, args.out / "nuance")
        rows, counts = emucompare.run(args.mame_bench / "compare.json", nres, args.hw,
                                      args.suite, args.out)
        for (m, n), k in sorted(counts.items(), key=lambda x: -x[1]):
            print(f"{k:5} mame {m:8} nuance {n}")
        print(f"report: {args.out / 'report.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
