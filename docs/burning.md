# Building, burning and capturing a run

## Build

```sh
make disc     # build/NUON.CD to burn, and build/nuance/NUON.CD for the emulator
make check    # host tests, including a full run in Nuance (about four minutes
              # the first time after a rebuild)
```

The build needs the VM Labs SDK (`SDK=` defaults to
`~/nuance-playtest/sdk/nuon-sdk`) and WINE for `CreateNuonCD`. The
emulator tests need Nuance's `nuance-cli` and `nuance-libretro-runner`
builds (`NUANCE_DIR=` defaults to `~/NuanceResurrection`).

## Burn

The N501 is fussy about CD-Rs. What worked:

- **Padding:** put about 300 MB of large files whose names sort before
  `NUON.CD` on the disc, and one after it, so the player's drive is up to
  speed by the time it reaches `NUON.CD`. Without padding the N501 ejected
  the disc.
- **8x or slower.** Discs burned at 16x and 24x stuck on "Loading" for
  good. The homebrew notes in `burnme10.txt` say the same.
- ISO 9660 level 1, single session, closed.

```sh
mkdir pad && cp build/NUON.CD pad/
for n in AAPAD1 AAPAD2 AAPAD3 ZZPAD1; do head -c 104857600 /dev/urandom > pad/$n.DAT; done
genisoimage -o probe.iso -V NUON_PROBE -iso-level 1 pad
xorriso -as cdrecord -v dev=/dev/sr0 speed=8 -sao probe.iso
```

A drive may list 24x as its slowest speed and still accept `speed=8`. Try
it with `-dummy` first and watch the speed it reports.

To check the burn, extract `NUON.CD` with `xorriso -osirrox on -indev
/dev/sr0 -extract /NUON.CD check.cd`, compare it with `build/NUON.CD`, and
run `xorriso -indev /dev/sr0 -check_media --`.

## Connect

- **Digital audio:** the player's coaxial or optical output into the S/PDIF
  capture card.
- **Video:** the player's component output into the video capture card.
- **Controller (optional):** in port 2, for the skip list.
- **Link adapter (later):** in port 1, see [link.md](link.md).

Copy `lab.toml.example` to `lab.toml` and fill in the devices.

## Run

Close anything else using the capture devices first (OBS holds both the
video device and, through PipeWire, the S/PDIF receiver). Start the
capture, then power the player on with the disc in.

The player shows "Loading" for a minute or two, then a warning that the
disc is not certified. Press **A** (or Enter on the remote) to launch it.
If even a retail NUON disc stays on "Loading", unplug the player for a
minute and try again.

```sh
PYTHONPATH=host python3 -m nuonprobe capture --out results/RUN --seconds 900
```

With power commands in `lab.toml`, `--power-cycle` switches the player off
and on for you. The suite itself takes about three minutes after launch.
The dumps then go out on the screen as well as S/PDIF, which takes a few
minutes more: the run is over when the third status row says `done` and
the fourth `monitor: waiting`. Disc 1.2 took nine minutes from launch;
900 seconds leaves room for the loading screen. While it runs, the
capture writes `preview.jpg` beside the recording once a second: the
capture holds the video device, so that is the way to watch the screen.
Do not seek into `video.mkv` while it is being written. Stopping `ffmpeg` and
`arecord` with SIGINT once the run is over leaves both files complete.

Then decode the run:

```sh
PYTHONPATH=host python3 -m nuonprobe decode results/2026-12-08-n501-1
```

This writes `results.json`, `dumps/` and `summary.txt` into the run
directory. To compare two runs, or a run with the emulator:

```sh
PYTHONPATH=host python3 -m nuonprobe compare results/RUN_A results/RUN_B
```

## What the screen shows

The top of the screen has these rows:

1. The disc version.
2. The audio rate and the suite's hash.
3. The test running now (`test N/COUNT id XXXXXXXX`), or `done: ...` at the end.
4. The skip list, or the monitor's state (`monitor: waiting`, `monitor: linked`).

The black area below holds data pages: a grid of cells with a white square
in each corner. They repeat the results for the video capture.

## If a test hangs the player

The third row shows the id of the test that hung. Everything sent before it
is already in the capture. Power-cycle the player, hold **START** during the
first two seconds, and skip that test:

- **Up and down** move through the list.
- **A** toggles skip or run.
- **START** runs the suite.

Holding the **NUON** button instead goes straight to the monitor.

## If S/PDIF is not bit-exact

`decode` reports `spdif: not_exact` and falls back to the video pages for
results and dumps. The player build puts the dumps on the screen too; the
emulator build does not, since it would take too long there.

On the N501 so far the stream arrives through a sample-rate converter
running at 1:1: every sample is an interpolation of its neighbours, with a
delay that drifts from burst to burst. That cannot be undone exactly. A
receiver that locks to the incoming S/PDIF clock, rather than resampling
to its own, should fix it.
