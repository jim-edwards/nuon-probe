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

1. stop all four MPEs (`mpectl` go clear) and clear `excepsrc`; set MPE
   0's caches as the player's BIOS leaves them, and the VDG's vidCtrl as
   the debug monitor had it for the hardware runs (`182`: the main channel
   on, 16-bit pixels), since the display's fetches change what a cache
   miss costs;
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
  body (`body_a_vcnt`, `over_b_hcnt`, ...). Their raw values depend on when
  the test ran. A timed test is compared instead by what `results.py`
  derives from them, cycles per packet group and per packet, which must be
  within 2% of the player's. A test with no other values whose stamps give
  no figures (no clock answered) shows as `timing`.
- **Cache traces**: a `trace_*` test's values are video counter stamps
  around each load. It is compared by which loads missed (exactly), the
  median hit and the quickest miss (within 2%). Something else on the
  player's bus holds some misses up by up to 20 ticks, differently from
  run to run, so the slower misses are not compared.
- **Carried values**: `cc_at_start`, the `start_*` cache tags and the
  fourth element after `ld_p` (`ld_p<n>_3`, which `ld_p` leaves alone) and
  `iram_before` (what instruction RAM held) hold
  what the test before left on the MPE, which depends on the order the tests
  ran in.

## First full run: the functional core

On 15 December 2026 the bench ran the whole link suite against MAME's
`nuon-dev` branch (`3f0c06fa4d`), the MPE core's first phase: every
instruction's results, no cycle timing. It compared 838 of the suite's 854
tests with run 12; the other 16 run on MPE 3 or need a partner MPE. The run
took 4.5 seconds.

| Status | Tests |
| --- | --- |
| ok | 396 |
| timing (only timing values) | 319 |
| diff | 74 |
| status (timed out in MAME) | 49 |

Every test of the units the first phase covers matches the player value for
value: the ALU, MUL, ECU and RCU tests of T8 (results and flags, branch
conditions, loop counters, index registers), the load, store and port
conflict hazards of T3, and the 58 window loads past the end of local
memory, which fault with the same `excepsrc` and `pcexec`.

| Group | ok | Left over, and why |
| --- | --- | --- |
| T0 identity | 1 of 5 | `config_*`: `mpectl` bits the BIOS sets and `intsrc` (interrupts); `video_config`: the video timing generator |
| T1 time base | – | timing only |
| T2 instructions | – | 210 timing only; 6 pixel loads and stores |
| T3 hazards | 273 of 285 | 12 pixel load tests (`ld_p_use_*`, `ld_p`, `st_p`) |
| T4 memory | 60 of 75 | the data cache (`dctag_*`, `trace_*`, `store_policy`), the instruction cache (`icache`), and `window_iram_1000_mpe0`, which reads whatever the player left in MPE 0's instruction RAM |
| T5 DMA | – | timing only |
| T7 interrupts | 0 of 3 | interrupts |
| T8 functional | 54 of 81 | the pixel tests (`t8p_*`) and bilinear addressing (`t8xy_*`) |
| T9 dumps | 8 of 64 | DMA: ROM and register dumps, pixel DMA and pixel maps |

Next, the second phase: cycle timing, the caches, DMA, the Communication
Bus and interrupts, and the pixel and bilinear operations.

## Second full run: pixels, bilinear addressing and the clock

Against `nuon-dev` at `2e3fe032ca`: pixel loads and stores, bilinear
addressing, and the Communication Bus with the video counters on it, so
the timed tests have a clock. 838 tests compared in 2.6 seconds.

| Status | Tests |
| --- | --- |
| ok | 694 |
| diff | 136 |
| status (timed out in MAME) | 4 |
| timing (no figures) | 4 |

| Group | ok | Left over, and why |
| --- | --- | --- |
| T0 identity | 1 of 5 | `mpectl` bits the BIOS sets, `intsrc`, the video unit's configuration registers |
| T1 time base | – | the Communication Bus round trip (29 ticks on the player) and the timers, which MAME does not count |
| T2 instructions | 216 of 216 | |
| T3 hazards | 306 of 306 | |
| T4 memory | 82 of 139 | the data and instruction caches: loads from SDRAM, the cache tags and traces |
| T5 DMA | 0 of 21 | Main Bus and Other Bus DMA |
| T7 interrupts | 0 of 3 | interrupts |
| T8 functional | 81 of 81 | |
| T9 dumps | 8 of 64 | DMA, including pixel DMA |

Every instruction's result and flags, and every instruction timing the
probe measures (one tick per packet, two more when a taken branch has the
`nop` form, results of loads and multiplies a tick late), match the player.

One thing the player does differently from the manual: without
chrominance normalisation, `st_p` saturates chroma to 0..255 as it does
luma, not to -128..127.

Next: the caches, DMA and interrupts.

## Third full run: DMA

Against `nuon-dev` at `41e807a8f2`: Main Bus and Other Bus linear DMA,
and pixel DMA with the N501's tiled pixel maps. 838 tests compared in
2.1 seconds; dumps are now checked by CRC.

| Status | Tests |
| --- | --- |
| ok | 741 |
| diff | 89 |
| status (timed out in MAME) | 4 |
| timing (no figures) | 4 |

| Group | ok | Left over, and why |
| --- | --- | --- |
| T0 identity | 1 of 5 | `mpectl` bits the BIOS sets, `intsrc`, the video unit's configuration registers |
| T1 time base | – | the Communication Bus round trip and the timers |
| T2 instructions | 216 of 216 | |
| T3 hazards | 306 of 306 | |
| T4 memory | 82 of 139 | the data and instruction caches |
| T5 DMA | 0 of 21 | DMA timing: MAME completes a command at once |
| T7 interrupts | 0 of 3 | interrupts |
| T8 functional | 81 of 81 | |
| T9 dumps | 55 of 64 | `ctlreg_*` (6): the control registers hold live pipeline state and values the BIOS set, so these dumps cannot match a bench run; `irom_dma_*` (3): their second 32 KB is whatever the dump buffer held, which `store_policy` writes through MPE 0's data cache |

All 46 pixel DMA and pixel map tests match: every tiled layout, clusters,
backward and vertical transfers, type 8 conversion, Z tiles and Z compare.
One thing the bench showed that the earlier runs had not: a 32-bit Z has
its halves swapped for odd x, as its pixel does.

DMA timing waits for better measurements. Each T5 test polls `mdmactl` in
a 6-tick loop, so a fixed latency gives group times in steps of 6, while
the player's averages fall between them (its DMA competes with the video
unit's on the Main Bus). The best linear latency per bus and direction
still misses by 3 to 9%, and Main Bus writes are not linear in length. A
probe sweep over lengths, timed with an unrolled poll, would settle it.

Next: the data and instruction caches.

## Fourth full run: the caches

Against `nuon-dev` at `97c44cbef0`: MPE 0's data and instruction caches,
with data cache timing. 838 tests compared in 2.1 seconds. Cache tests
start from the tags and way pointer the player recorded when it began them.

| Status | Tests |
| --- | --- |
| ok | 777 |
| diff | 54 |
| timing (no figures) | 4 |
| status (timed out in MAME) | 3 |

| Group | ok | Left over, and why |
| --- | --- | --- |
| T0 identity | 1 of 5 | `mpectl` bits the BIOS sets, `intsrc`, the video unit's configuration registers |
| T1 time base | – | the Communication Bus round trip and the timers |
| T2 instructions | 216 of 216 | |
| T3 hazards | 306 of 306 | |
| T4 memory | 118 of 139 | SDRAM timing beyond a fixed miss cost: strides of 256 and 512 bytes, `replace_*`, and `trace_*`, whose values are raw counter stamps per load |
| T5 DMA | 0 of 21 | DMA timing |
| T7 interrupts | 0 of 3 | interrupts |
| T8 functional | 81 of 81 | |
| T9 dumps | 55 of 64 | the control register dumps; the second half of `irom_dma` |

Every cache tag test matches: one way pointer for the whole cache, a miss
filling the way after it, dirty bits, the store miss that fills a tick
late, write-back that DMA does not see. Hits cost a tick for each way
searched past the last one used, as the manual says, and a miss 46 ticks
from Main Bus SDRAM and 72 from the System Bus.

Next: interrupts.

## Fifth full run: interrupts

Against `nuon-dev` at `3689092049`: interrupts, with five ticks from
a software interrupt to its handler. 780 tests match (838 compared); the
three T7 tests now match, and nothing else changed.

What is left needs more than the bench has: DMA timing and SDRAM timing
past a fixed miss cost want new measurements; the control register dumps
and the second half of `irom_dma` hold state a bench run cannot have; T1
wants the Communication Bus round trip and running timers.

## Sixth full run: two MPEs and the bus's timing

Against `nuon-dev` at `ca9bea1240`. The bench now runs the tests that
need a partner MPE (it starts the partner 2 ms early, as the probe does),
leaves each MPE quiet between tests as the probe's runner does, and
compares the time base test by its figures. MAME runs the MPEs in step, a
tick at a time. 850 tests compared in 4.5 seconds.

| Status | Tests |
| --- | --- |
| ok | 791 |
| diff | 58 |
| timing (no figures) | 1 |

New since the fifth run: T1 3 of 3 (a read from the video unit or the
timers is answered 18 ticks after the request), T6 8 of 8 (a packet takes
5 ticks to cross the bus; a refused one fails after 3; round trips of 29
ticks, 35 by interrupt).

The data cache's way pointer read at the end of `store_policy` depends on
where earlier tests left it, which that test does not record, so it is
counted as carried.

## Seventh full run: DMA timing

Against `nuon-dev` at `946f437001`. A DMA transfer now takes time: a
fixed cost and a cost per long by bus and direction, fitted to the
dmatick tests, then the bus busy a little longer (13 ticks and a part of a
tick per long), fitted to T5's back-to-back transfers. The Main Bus is
shared by all MPEs; each MPE's Other Bus transfers wait only for its own.

The player's DMA times vary between runs by up to 11.5%, so the bench
compares T5 within 12% (other timing stays at 2%), and dmatick tests by
ticks per transfer.

Against run 12: 814 of 850 match (T5 23 of 25, from none). Against run
15 (probe 1.13, 916 tests): 852 match. What differs there: dmatick
lengths where the player jumped (12 of 46), and the cache-miss sweeps,
which differ from MAME's fixed fill costs by up to 5% either way in both
runs, as much as the two runs differ from each other.

## MAME and Nuance against the player

`emu-compare` puts a bench run next to a run of the probe disc in Nuance,
each compared with the same run on the player, test by test:

```bash
make -C probe B=../build/nuance NUANCE=1     # the disc for Nuance
python3 -m nuonprobe emu-compare --mame-bench results/mame-bench
```

Without `--nuance FILE` it runs the disc in Nuance first (about two
minutes) and keeps those results in `OUT/nuance/`. `OUT/report.md`
(default `results/emu-compare/`) has a table of the status pairs, every
test MAME does not get right with what Nuance gives for it, and every test
only Nuance gets wrong; `OUT/three-way.json` has every test.

First run, 18 December 2026 (probe 1.13, `nuon-dev` at `0f2f1088e5`,
Nuance's libretro core built from `port-testing` on 1 December), against
run 12:

| Tests | MAME | Nuance |
|---:|---|---|
| 323 | ok | ok |
| 323 | ok | timing (Nuance gives no clock stamps) |
| 75 | ok | ended differently (a fault or not) |
| 48 | ok | different values |
| 46 | ok | not in Nuance's run |
| 19 | different values | different values |
| 15 | different values | timing |
| 1 | timing | timing |

No test that Nuance gets right is wrong in MAME. Of the 19 both get
wrong, four fail the same way: `mpectl` on MPEs 1 and 2 (`8002` where the
player reads `8882`), and the low control registers of MPEs 0 and 1.
