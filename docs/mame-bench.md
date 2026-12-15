# The MAME bench

`mame-bench` runs the link build's MPE tests on the NUON in MAME's `n501`
machine and compares every value with a run on the player. It is how the
MAME core is checked against the hardware, test by test.

```sh
cd host
python3 -m nuonprobe mame-bench --only '^t8_add$'
```

Defaults: MAME at `~/sand/mame/n501`, ROMs in `~/sand/nuon/roms`, the link
build in `build/link`, and run 12 (`docs/results/2026-12-15-n501-run12.json`)
as the reference. Results go to `results/mame-bench/`: `bench.txt` (MAME's
lines) and `compare.json` (one entry per test).

## How a test runs

`mamebench.py` takes each test's code out of `build/link/probe.elf`, from
its entry label to `<entry>_end`: the block the probe copies to an MPE's
instruction RAM. `mame_bench.lua` then does in MAME what `probe/src/mpe.c`
does on the player:

1. stop all four MPEs (`mpectl` go clear) and clear `excepsrc`;
2. clear the first 4 KB of the MPE's data RAM and write the dump parameters
   at `20100F00`: the dump buffer (where the hardware run had it, as the
   window tests read it back; otherwise `40200000`), 2 MB, and `40400000`;
3. copy the code to `20300000`, write `pcexec` and set go;
4. every emulated millisecond, check `20100FFC` for `DONE` (`444F4E45`).
   Once it is there, the test's values are read from `20100000`. If the MPE
   stops without it, or the time runs out, a non-zero `excepsrc` makes it a
   fault (reported with `pcexec`), otherwise a timeout.

The time limit is the test's own, capped by `--timeout-ms` (100 ms of
emulated time by default).

Left out: the probe's own tests on MPE 3, and tests with a partner MPE.

## What the comparison says

| Status | Meaning |
| --- | --- |
| `ok` | every value matches (for a fault: `excepsrc` and `pcexec`) |
| `diff` | both ran to the end; `first_diff` names the first value that differs |
| `status` | one finished and the other did not, or faulted differently |
| `missing` | the test was asked for but MAME printed no line for it |

Two kinds of values are left out of the comparison:

- **Timing values**: the video counter and timer stamps around a timed
  body (`body_a_vcnt`, `over_b_hcnt`, ...). They wait for the core to count
  cycles. A test with nothing else shows as `timing`.
- **Carried values**: `cc_at_start` and the `start_*` cache tags hold what
  the test before left on the MPE, which depends on the order the tests ran
  in.
