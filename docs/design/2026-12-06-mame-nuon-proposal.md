# NUON in MAME: a measured, cycle-accurate reference

Status: proposal, 2026-12-06

## Why

Two NUON emulators are developed side by side, with different jobs:

- **Nuance** is for playing games. Speed and compatibility come first, and
  high-level shortcuts (such as its replacement BIOS) are fine.
- **MAME** becomes the reference. It runs the MPEs cycle by cycle, does what
  the real chip does rather than what happens to make games run, and comes
  with detailed documentation of the hardware.

"Cycle-accurate" needs ground truth. The VM Labs manuals give pipeline rules
and register descriptions, but not cache-miss, bus-arbitration or DMA timing
in enough detail. The ground truth is a real **Samsung DVD-N501**, running
test discs built with the VM Labs SDK and reporting what it measures.

## Goals

1. A cycle-accurate model of the four MPEs in MAME, merged into
   mamedev/mame through reviewable pull requests.
2. Detailed hardware documentation, where every fact names its source: the
   manual, a measurement (test and run id), or an inference.
3. A hardware probe disc and host tools that measure the N501 and produce
   machine-readable results.
4. Every measurement becomes a regression test that MAME must pass.
5. Later: the N501 machine in MAME boots its real flash and runs titles from
   the `nuon` software list.

## Non-goals

- Speed and playability. That is Nuance's job.
- A high-level BIOS replacement in MAME.
- Other players (RCA, Toshiba, Motorola) and Aries 3 boards. Aries 3
  differences are recorded from the manual only, marked as unmeasured.
- DVD-Video playback and the full TLCS-900 player firmware, until the boot
  path needs them.

## Anti-goals

These would make the project a failure even if things appear to work:

- Timing that looks right without a measurement or a documented rule behind
  it. Unmeasured timing is labelled as a guess in code and docs.
- Code derived from Nuance (it has no open license) or text copied from the
  VM Labs manuals (proprietary). Facts only, written in our own words.
- Any mention of AI in the MAME fork's commits or pull requests.
- Large mixed pull requests upstream.

## Constraints and known facts

- **Chip revision.** The N501's NUON chip is marked `XCMMP-L3CZP`. The
  architecture manual (revision 26) lists MMP-L3C as **Aries 2**, so
  measurements describe Aries 2. MAME's existing core is labelled Aries 3.
  On Aries 2, MPE 0 has 8 KB data RAM and 8 KB instruction RAM; MPEs 1-3
  have 4 KB each. The system clock is 54 MHz (108 MHz crystal / 2).
- **Memory map (per MPE).** Data ROM `$20000000`, data RAM `$20100000`,
  instruction ROM `$20200000`, instruction RAM `$20300000`, data tags
  `$20400000`, instruction tags `$20480000`, control registers `$20500000`.
  The instruction ROM is undumped. A configuration register reports whether
  an MPE starts halted, at the base of instruction ROM or at the base of
  instruction RAM after reset.
- **Timing sources.** No per-MPE cycle counter was found in the manual. Candidate
  clocks are the video timebase counters (which count 54 MHz cycles), the
  three system timers with their prescaler, and the watchdog (54 MHz
  cycles). The probe disc calibrates these against each other first.
- **Output channels.** The audio block can send raw 16- or 32-bit samples to
  the IEC 958 (S/PDIF) output. The video block drives component output. Jim
  has capture hardware for both.
- **Input channel.** The controller ports can be driven directly through
  hardware registers (`ctrlCmd`, `ctrlSData`, `ctrlStat`, `ctrlRData` and
  their port-2 counterparts): 32-bit transfers in both directions, with a
  programmable bus clock (half-period in system clocks, 12 bits). The
  community Polyface documentation in joypad-os (Apache-2.0) describes the
  wire: one tri-state data line, clock driven by the player, 64-bit packets
  with CRC-16.
- **Disc builds.** The SDK toolchain is llama, mgcc, vmld, vmstrip and
  coffpack, plus CreateNuonCD (Windows-only, run under WINE). `NUON.CD`
  must be 4.5 MB or smaller, burned to CD-R or CD-RW as ISO 9660 in
  track-at-once mode. Burning is slow, so each burned disc must collect as
  much as possible.
- **MAME.** New MAME files are BSD-3-Clause and follow MAME conventions
  (device interfaces, `logmacro.h`, debugger state, save states). Upstream
  already has the disassembler (`src/devices/cpu/nuon/nuondasm.cpp`, Olivier
  Galibert), a 2018 core skeleton (`nuon.cpp`, Ryan Holtz) whose methods are
  undefined, the N501 driver skeleton (`src/mame/samsung/dvd-n5xx.cpp`, with
  the NUON line commented out and the 2 MB flash dumped), and `hash/nuon.xml`
  (8 DVD CHDs).
- **This machine.** Only about 1.9 GB of disk is free. That is enough for the
  probe disc work but not for a MAME clone and build, so space has to be
  freed (or MAME built elsewhere) before Phase 2.

## Approaches considered

- **A. Test bench first, then the real player (chosen).** A minimal way to
  load a test program straight into MPE memory and run it in MAME, without
  BIOS or host CPU. The core grows one measured subsystem at a time, then the
  N501 machine boots the real flash. Games come late, but every cycle is
  backed by a measurement.
- **B. Real player first.** Enable the N501 driver and implement whatever the
  boot path hits. Visible progress sooner, but it runs into the undumped
  instruction ROM, the TLCS-900 side and the DVD drive before any timing
  reference exists, so timing would be guessed and later rewritten.
- **C. Port Nuance's interpreter, add timing later.** Rejected: Nuance has no
  open license, and an interpreter built for speed has the wrong structure
  for cycle accuracy.

## Overview

```
  N501 + probe disc ──S/PDIF──▶ audio capture ─┐
        ▲          ──component▶ video capture ─┤
        │                                      ▼
   link adapter ◀──USB──── host tools ──▶ results/*.json ──▶ MAME replay tests
   (controller port 2)                         │
                                               ▼
                                       docs/hardware/*.md
```

The work has four parts: the probe disc, the link, the host tools, and MAME.
The probe disc and the MAME core grow together.

## Part 1: the probe disc

### Principle

The burned disc should be a stable foundation that rarely needs reburning.
It carries a complete automatic test suite, so a single burn gives useful
data with no extra hardware. It also carries a small resident monitor, so
later tests can be uploaded through the controller port instead of burned.

### Boot and takeover

The player's BIOS loads `NUON.CD` and starts it. The probe keeps the BIOS
running and uses its calls to set up video and audio and to load and start
code on the other MPEs. Each measured region runs with its MPE's interrupts
masked, so BIOS activity cannot disturb it. The first tests record what the
BIOS left behind: the state of each MPE, the interrupt configuration, the
video and audio setup, and a snapshot of the BIOS's main-memory area. A full
takeover (stopping the BIOS everywhere) is left for later, once those
records show what it would take.

### Output channels

- **S/PDIF (bulk data).** Results go out as a framed stream of raw PCM
  samples. Each frame has a sync word, a sequence number, a type, a length,
  a payload and a CRC-32. The stream starts with a fixed test pattern so the
  decoder can tell whether the path is bit-exact. If it is not (resampling,
  dithering or volume scaling somewhere between the chip and the jack), the
  status page says so and the suite switches bulk data to video.
- **Component video (status and fallback).** One part of the screen shows
  the current test id, pass/fail counts and a CRC for each result block. The
  rest can carry data as a grid of large two-colour cells with a per-frame
  CRC, readable from a capture even with analogue noise. The cell size is
  chosen from the channel test.

Every result is sent the moment it is produced, so a hang in a late test
does not lose earlier results.

### Automatic suite

Ordered from safest to riskiest. Each test has a stable id. The suite only
reads unknown registers and never writes them.

| Group | What it measures |
|-------|------------------|
| T0 Identity | Chip and MPE identification registers, memory sizes, reset behaviour flags, BIOS-left state |
| T1 Timebase | Which counters give cycle resolution, their rates and read latency, cross-checked against each other |
| T2 Instructions | Issue cost of each instruction and packet form (16/32/48/64-bit, prefixed), which units co-issue in one packet, branch and delay-slot behaviour, `rc0`/`rc1` decrement, on each MPE |
| T3 Hazards | Result latency per unit (ALU, multiply, load), register read-after-write distances, control-register access latency, stall cases |
| T4 Memory | Local RAM access, instruction and data cache behaviour on MPEs 0 and 3 (hit, miss, line size, associativity via the tag RAMs), main-bus and other-bus latency |
| T5 DMA | Linear and pixel DMA on both buses: latency, throughput, ordering, status timing, effect on the issuing MPE |
| T6 Communication bus | Send/receive latency between every MPE pair, contention, behaviour when a receiver is full |
| T7 Interrupts | Latency from timer, communication-bus and software interrupts to the handler, priorities, return behaviour |
| T8 Functional edge cases | Flags, saturation, extreme shift counts, multiply rounding, vector operations, using seeded random operands; results stored in full for small sets and as hashes for large sets |
| T9 Dumps | Read attempts of instruction ROM, data ROM and the tag RAMs on each MPE; a read-only walk of control-register space; flash and boot areas on the main bus. Each is an attempt: if a read faults or returns bus noise, the result says so |

A test that hangs shows its id on screen. A skip list can be entered with
the controller on the next boot, so one bad test never blocks the rest.

### Resident monitor (link mode)

If a link adapter answers on controller port 2, the probe starts a small
monitor instead of (or after) the automatic suite. Commands: ping, read
memory, write memory, start an MPE at an address, stop an MPE, read MPE
state, and select the S/PDIF stream. Every block has a CRC and is retried on
error. The monitor can replace its own link driver with an uploaded one, so
the burned copy only has to be good enough to bootstrap.

With the link and a switchable power outlet, the loop needs no hands: power
on, the probe boots, tests are uploaded and run, both captures are decoded,
and results are compared, all from the host.

### Source layout and toolchain

- Tests are written in llama assembly for exact control over packets and
  alignment. The framework (menu, framing, video pages) may use mgcc where
  timing does not matter.
- Each test is described in one place (id, description, MPE, code, result
  schema). The same description is used to build the disc, to decode
  results, and to drive MAME replay.
- The build produces `NUON.CD` through vmstrip, coffpack and CreateNuonCD
  under WINE, and checks the 4.5 MB limit.

## Part 2: the link adapter

An RP2040 board (Raspberry Pi Pico or similar) on controller port 2, wired
through a cut extension cable, and connected to the host over USB serial.
Its firmware implements the Polyface physical layer (based on joypad-os,
Apache-2.0) and passes 32-bit words between USB and the player. Because the
monitor drives the controller hardware directly, it does not need the full
Polyface enumeration that the BIOS uses. The link is a bonus: the automatic
suite works without it.

## Part 3: host tools

- **Capture.** S/PDIF through ALSA at the stream's native rate with no
  resampling. Component video through ffmpeg.
- **Decoders.** One for the S/PDIF frame stream and one for the video cell
  pages. Both check CRCs and report gaps.
- **Results.** One JSON file per run, committed under `results/`, holding the
  run id, date, player, chip revision, disc version and per-test values.
- **Compare.** Diff two runs, or a run against MAME replay output.

## Part 4: MAME

### Fork and upstream

Fork at `jim-edwards/mame`, one topic branch per pull request, each based on
mamedev master. The first pull requests are the ones most likely to be
accepted alone: the core executing instructions correctly, then timing, then
system devices.

### Device structure

- **One CPU device per MPE.** Each MPE is its own `cpu_device` with its own
  memory map, registers and debugger state, so the MAME debugger can step
  each one. This replaces the skeleton's single device holding four MPEs, in
  agreement with the existing maintainers.
- **A parent Aries 2 device.** It owns what the MPEs share: the main bus
  (SDRAM) and other bus, the communication bus, the DMA engines, system
  timers, the video timebase and display generator, audio and IEC 958, the
  controller ports, and later the BDU/VLD.
- **Execution.** An interpreter steps the pipeline cycle by cycle. Packet
  issue costs, result latencies and stall rules come from tables that cite
  the tests behind them. No recompiler.
- **Synchronisation.** The communication bus and shared DMA need tight
  interleaving between MPEs. Use MAME's scheduler with quanta short enough to
  keep cross-MPE timing exact where tests show it matters.
- **Disassembler.** Reuse `nuondasm.cpp` and cross-check it against the
  nuon-llvm disassembler.

### Test bench and replay

A way to load a test program (COFF) into an MPE's memory and run it without
the BIOS, preferably as a quickload option of the N501 driver rather than a
separate fake machine, so upstream gets one machine. MAME's Lua scripting
loads each test, runs it, reads the results from memory and compares them to
the hardware run. The fork runs these in CI.

## Part 5: documentation

`docs/hardware/` in this repository, one page per subsystem (MPE pipeline,
instruction timing, caches, buses, DMA, communication bus, interrupts,
video, audio, controller ports, boot). Each fact is tagged with its source:
the manual section, a measurement (test id and run id), or "inferred". MAME
source comments summarise and link to these pages.

## Phases

1. **First probe disc.** Automatic suite, both output channels, resident
   monitor, host decoders. Burn and run once. *(Starts now.)*
2. **Analysis and link.** Decode run 1, write up the first hardware pages,
   build the link adapter, then iterate over the link instead of burning.
3. **MAME core, functional.** Free disk space, fork MAME, make the core
   execute instructions correctly, add the bench and replay. First upstream
   pull request.
4. **MAME timing.** Pipeline, hazard, cache, bus, DMA, communication bus and
   interrupt timing from measurements. Multi-MPE.
5. **The N501 machine.** Aries 2 system devices and a real-flash boot. If the
   instruction ROM cannot be dumped, its documented behaviour is modelled and
   labelled as such.
6. **Software.** Titles from the `nuon` software list.

## Risks

- **S/PDIF is not bit-exact or not wired to the chip.** Fall back to video
  cells. The channel test finds out on the first boot.
- **The instruction ROM cannot be read from software.** The N501 boot then
  depends on modelling its behaviour, labelled as inferred.
- **The BIOS interferes with takeover.** The first tests record the BIOS
  state, and the takeover steps are reported before risky tests run.
- **A test hangs the player.** Ordering, the live test id and the skip list
  keep one bad test from blocking the rest.
- **The controller link does not come up.** The automatic suite stands
  alone, and the monitor can be fixed by uploading a new link driver once
  any link works.
- **Upstream wants a different structure** (for example, the bench as a
  separate machine). Ask the maintainers early, before the core grows large.

## Left to the builder

- The exact test list within each group, and the order inside groups.
- Frame and cell formats, sync words, cell sizes and video page layout.
- Which MPE hosts the monitor, and how the probe stops BIOS activity.
- Names of tests, files and tools.

## Lab setup (decided 2026-12-06)

- The S/PDIF and component capture cards are installed in the development
  machine, the same one that runs the host tools.
- The N501's power will be switchable from the host, so the host can
  power-cycle it after a hang.
- An RP2040 board and a NUON controller or extension cable are available for
  the link adapter.
- This repository is published as `jim-edwards/nuon-probe` on GitHub.

Until the capture cards and power control are in place, the host tools are
tested against synthetic captures generated from the same frame and cell
formats.
