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

Burn `build/NUON.CD` alone to a CD-R or CD-RW, as an ISO 9660 disc, in
**track-at-once** mode. Do not use disc-at-once, session-at-once or raw. The
Samsung N501, N504 and N505 boot such discs.

## Connect

- **Digital audio:** the player's coaxial or optical output into the S/PDIF
  capture card.
- **Video:** the player's component output into the video capture card.
- **Controller (optional):** in port 2, for the skip list.
- **Link adapter (later):** in port 1, see [link.md](link.md).

Copy `lab.toml.example` to `lab.toml` and fill in the devices.

## Run

Start the capture first, then power the player on with the disc in:

```sh
PYTHONPATH=host python3 -m nuonprobe capture --out results/2026-12-08-n501-1 --seconds 900
```

With power commands in `lab.toml`, `--power-cycle` switches the player off
and on for you. The full suite takes a few minutes. The dumps add about 15
seconds of audio at the end.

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
results. Dumps are not on the screen by default.
