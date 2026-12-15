# MAME MPE Core, part 3 (DMA) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** MPEs move data by DMA, linear and pixel, over the Main Bus and the Other Bus, as the player does, so the probe's DMA, dump and pixel map tests match.

**Architecture:** The MPE owns its DMA registers (`mdmactl`/`mdmacptr` at `20500600`/`20500610`, `odmactl`/`odmacptr` at `20500500`/`20500510`); writing a command pointer hands the command to the Aries device, which reads it from the MPE, moves the data through its Main Bus or Other Bus address space, and tells the MPE when it is done. Pixel DMA lays pixels out in SDRAM in the tiled layout the probe measured (Hardware-Tests wiki, "Pixel DMA lays pixel maps out in tiles"). The bench learns to check dumps by CRC.

**Tech Stack:** MAME C++17, MAME Lua, Python 3 stdlib.

**Spec:** `docs/design/2026-12-06-mame-nuon-proposal.md` (Part 4, Phase 4); facts: Hardware-Tests wiki (pixel layouts, DMA costs) and run 12.

## Global Constraints

- No code, tables or text from Nuance. Manual semantics in our own words, and probe measurements. No manual text copied into MAME.
- No mention of AI in MAME code, comments or PR text. Trailers allowed on the fork, none on nuon-probe.
- MAME style; work on `nuon-dev`; build `make SUBTARGET=n501 SOURCES=src/mame/samsung/dvd-n5xx.cpp USE_QTDEBUG=0 -j8`.
- Reference run 12; timing within 2%.

## Review Focus

1. **DUP and DIRECT** repeat one long over the whole transfer (the probe clears its buffers with DUP). Test: every `pixmap*` test, which clears 4 KB with DUP before writing (Task 2).
2. **REMOTE clear** means the internal address is the requesting MPE's own memory, whatever MPE asks. Test: the dump tests on MPEs 1 and 2 (Task 2).
3. **Tiles per row are counted mod 128.** Test: `pixmap2_t4_w720` puts row 8 at 52 tiles (Task 4).
4. **Backward transfers count down from x, wrapping at 1024.** Test: `pixmap2_t4_A_x0_8x1` (Task 4).
5. **Z compare inhibits per pixel; ZZZ = 7 writes pixels only.** Test: `pixdma_t5_zcompare`, `pixmap2_t5_pixels_only` (Task 4).

---

## File Structure

MAME `src/devices/cpu/nuon/`:
- `nuon.h`, `nuon.cpp` — DMA registers, the request to the Aries device, done/active state.
- `aries.h`, `aries.cpp` — command execution on both buses (linear).
- `ariesdma.cpp` (new) — pixel DMA: the tiled address of a pixel, type conversions, Z.
- `scripts/src/cpu.lua` — the new file.

nuon-probe: `host/nuonprobe/mamebench.py`, `mame_bench.lua`, `host/tests/test_mamebench.py`, `docs/mame-bench.md`.

---

### Task 1: Dumps and buffers in the bench

**Interfaces:**
- Lua: for a test of kind `dump`, after `DONE`, read `bytes` from `20100000` and that many bytes of the dump buffer from the Main Bus (`:nuon` space `main_bus`), and print `dump <name> <hex>`; the `bench` line carries `bytes` alone.
- Python: `parse_output` keeps dumps in `{"dump": bytes}`; `bench_values(name, got)` gives `[bytes, crc32]` with `zlib.crc32` (the probe's CRC: big-endian words). `dump_params(hw)` also takes the pixel buffer from a test's `base` value (the `pixmap*`/`pixdma*` tests).
- Bench data carries each test's `kind`.

- [ ] **Step 1: Tests** `test_parse_output_with_a_dump` (a `dump x 0102...` line gives bytes and crc), `test_dump_params_take_the_pixel_buffer` (a `pixmap_t4_16x16` result with `base` sets params[2]). Run — fail.
- [ ] **Step 2: Implement; run** — pass. Commit nuon-probe `host: mame-bench checks dumps by CRC and uses the player's pixel buffer`.

### Task 2: Main Bus linear DMA

**Interfaces:**
- MPE: `mdmactl` reads pending (bit 4) and active (bits 3-0); writing `mdmacptr` (vector-aligned local address) asks `nuon_aries2_device::dma_request(int mpe, bool other_bus, u32 cmd_addr)`. Done: `nuon_mpe_device::dma_done(bool other_bus)`.
- Linear command: flags (bit 28 REMOTE, 27 DIRECT, 26 DUP, 23-16 length in longs, 15-14 type, 13 READ, 4-0 mode), base address (SDRAM or MPE, system address), internal address (MPE; local to the requester unless REMOTE). DIRECT carries the data in the third long and implies DUP. Modes other than contiguous longs log and are skipped.
- Done at once in this task (timing is Task 5).

- [ ] **Step 1: Run the bench** `--only '^(dtrom_dma|irom_dma|ctlreg_)'` — diff (crc 0).
- [ ] **Step 2: Implement.**
- [ ] **Step 3: Run** — `dtrom_dma_mpe0` and `irom_dma_*` match by CRC; `ctlreg_*` as far as the control registers they read are emulated.
- [ ] **Step 4: Commit** MAME `cpu/nuon: Main Bus linear DMA.`

### Task 3: Other Bus linear DMA

Same command shape (flags, base, internal), Other Bus space; length up to 255 longs.

- [ ] **Step 1: Run the bench** `--only '^other_'` — record.
- [ ] **Step 2: Implement.** **Step 3: Run** — functional values match; timing is Task 5.
- [ ] **Step 4: Commit** MAME `cpu/nuon: Other Bus linear DMA.`

### Task 4: Pixel DMA

**Interfaces:**
- `u32 nuon_aries2_device::pixel_address(u32 base, u32 xsize, int x, int y, u8 type, bool cluster, bool z)` — the tiled byte address of pixel (x, y), from the wiki's tables: 128-byte tiles (4×8 32-bit, 8×8 16-bit, 16×8 8-bit, 32×8 4-bit), across then down, tiles per row = xsize × 8 / tile width mod 128; the XOR bits in each table; cluster 2×2 tiles; Z tiles before pixel tiles for types 5 and 6 with h1 (16-bit) or word bit 0 (32-bit) inverted; base added.
- Pixel command: flags, SDRAM base, x (pos 10-0, len 25-16), y, MPE address; mode C (11), B (9), V (8), type (7-4), ZZZ (3-1), A (0); DIRECT pixel form; CHAIN logged.
- Transfer order: x then y (V: y then x); A counts x down from x (V: y), B counts y down; x wraps at 1024.
- Type conversions per the manual's table, for the types the tests use (1-6, 8, type 5 with ZZZ 7).

- [ ] **Step 1: Run the bench** `--only '^(pixdma|pixmap)'` — record.
- [ ] **Step 2: Implement.** **Step 3: Run** — all `pixmap*`, `pixdma*` match.
- [ ] **Step 4: Commit** MAME `nuon/aries: Pixel DMA, with the N501's tiled pixel maps.`

### Task 5: DMA timing

A command takes ticks before `pending` clears and more before `active` drops, from T5: fit `cycles = a + b × longs` per bus and direction to run 12's `main_read_*`, `main_write_*`, `other_read_*`, `other_write_*`, and keep the MPE's `active` set until then.

- [ ] **Step 1: Run the bench** `--only '^(main_|other_)'` — record cycles per DMA against run 12.
- [ ] **Step 2: Fit and implement.** **Step 3: Run** — within 2% where one MPE runs alone.
- [ ] **Step 4: Commit** MAME `nuon/aries: DMA takes time.`

### Task 6: Third full run

- [ ] **Step 1: Run the whole bench**; **Step 2:** write it up in `docs/mame-bench.md` and on the wiki; commit and push.
