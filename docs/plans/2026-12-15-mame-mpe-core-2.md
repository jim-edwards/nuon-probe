# MAME MPE Core, part 2 (pixels, bilinear addressing, first timing) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Finish the MPE instruction set (pixel loads and stores, bilinear addressing), then give the core the clock the probe measures time with (Communication Bus reads of the video counters) and the first cycle costs, so the bench can check timing.

**Architecture:** Pixel and bilinear work stays in `nuonmem.cpp`. The Communication Bus lives in the Aries device (`aries.cpp`), which routes packets between MPE transmit and receive buffers and answers reads for the video output controller (ID 65) and miscellaneous IO (ID 69) from emulated time. Cycle costs live in `step()`. The bench compares timing tests by the figures `results._derive` computes (cycles per packet and per group), never by raw counter stamps.

**Tech Stack:** MAME C++17, MAME Lua, Python 3 stdlib.

**Spec:** `docs/design/2026-12-06-mame-nuon-proposal.md` (Part 4, Phases 3 and 4); hardware facts: the fork wiki's Hardware-Tests page and `docs/results/2026-12-15-n501-run12.json`.

## Global Constraints

- No code, tables or text from Nuance. Semantics from the VM Labs manual, in our own words, and from probe measurements. No manual text copied into MAME.
- No mention of AI in MAME code, comments or PR text. Commit trailers allowed on the fork; none on nuon-probe.
- MAME style: tabs, `u32`/`s32`, `LOGMASKED`, `VERBOSE 0`.
- Work on `~/sand/mame` `nuon-dev`; build `make SUBTARGET=n501 SOURCES=src/mame/samsung/dvd-n5xx.cpp USE_QTDEBUG=0 -j8`.
- Reference run: run 12. Timing is compared within 2% (the spread between player runs).

## Review Focus

1. **Type 6 pixels** carry the pixel's low byte in bits 7-0 of the third element, both ways, and `st_pz` writes Z after the pixel (measured, disc 1.5-1.6). Test: `t8p_type6`, `t8p_type6_chnorm` (Task 1).
2. **`ld_p` leaves the fourth element alone**; `ld_pz` writes it. Test: `t8p_type2`, `t8p_type4`, `t8p_type4_z` (Task 1).
3. **Bilinear width 0** leaves the y term out; `x_rev` reverses from the top of rx. Test: `t8xy_w0`, `t8xy_xrev` (Task 2).
4. **A Communication Bus read with nothing answering** returns no packet: the probe's poll gives up with -1. Test: a bench run before Task 3 shows `NO_REPLY` stamps; after it, real stamps (Task 3).
5. **A taken branch costs two more ticks whether or not its delay slots are filled.** Test: `bra_delay_slots_*` 1.67, `bra_taken_nop_*` 3.0, `flags_branch_d0-3_*` 2.0/1.67/1.5/1.4 (Task 4).

---

## File Structure

MAME `src/devices/cpu/nuon/`:
- `nuonmem.cpp` — pixel formats, bilinear address generation.
- `aries.h`, `aries.cpp` — the Communication Bus, the video counter and timer registers it answers for.
- `nuon.h`, `nuon.cpp` — commctl/commxmit/commrecv/comminfo, delivery into the receive buffer, cycle costs.

nuon-probe:
- `host/nuonprobe/mamebench.py` — timing comparison on derived values.
- `host/tests/test_mamebench.py`.
- `docs/mame-bench.md` — the second full run.

---

### Task 1: Pixel loads and stores (linear)

**Files:** Modify `nuonmem.cpp`, `nuon.h`.

**Interfaces:**
- Produces: `void load_pixel(u32 addr, u8 type, bool chnorm, bool z, u8 vreg)` and `void store_pixel(u32 addr, u8 type, bool chnorm, bool z, u8 vreg)`; `type` is `linpixctl` bits 23-20 for linear forms (Task 2 passes the xyctl/uvctl type). Pixel sizes in bytes: type 1 ½, 2 2, 3 1, 4 4, 5 4, 6 8.
- Load layout per manual (each element bits 29-22 hold the 8-bit field, 31-30 sign for Cr/Cb; type 2/5 16-bit fields at 29-25 + bit 24 for Y's sixth bit); types 1 and 3 put `clutbase | index << 2` in element 0 and zero in 1-2; chnorm subtracts 128 (`0x20000000` at bit 29) from Cr and Cb and sign-extends. `ld_pz` writes element 3: type 4 control byte `P[7:0] << 22`, type 5 `Z << 16`, type 6 the Z long.
- Stores (types 4, 5, 6 only): saturate Y to 0..255 and Cr/Cb to -128..127 from bits 29-22 with the sign above, add 128 to Cr/Cb with chnorm.
- Type 6 low byte: bits 7-0 of element 2 load from and store to the pixel's byte 3.

- [ ] **Step 1: Run the bench** `--only '^(t8p_|ld_p|st_p|vec_alu)'` — record: all timeout (operation 207/20c).
- [ ] **Step 2: Implement.**
- [ ] **Step 3: Run the bench** — every `t8p_*` and `ld_p`/`st_p`/`vec_alu` test whose values are functional matches run 12.
- [ ] **Step 4: Commit** MAME `cpu/nuon: Pixel loads and stores.`

### Task 2: Bilinear addressing

**Files:** Modify `nuonmem.cpp`.

**Interfaces:**
- Produces: `u32 bilinear_address(bool uv, u8 &type, bool &chnorm)`; ctl layout (xyctl/uvctl): rev-x bit 30, rev-y 29, chnorm 28, mipmap 26-24, type 23-20, x tile 19-16, y tile 15-12, width 10-0.
- Address = base + (y × width + x) × element size, where x and y are the integer parts after mipmap (binary point at 16 + mipmap), tile masks clear the top n bits of the register first, and rev reverses the integer bits from the top of the register. Element size by type: pixel sizes above, 8 → 1, 9 → 2, A → 4, C → 8, D → 16.
- `ld_b/ld_w/ld_s/ld_sv/ld_v (xy|uv)` use the type's element size; `ld_p/ld_pz/st_p/st_pz (xy|uv)` use Task 1 with that type and chnorm.

- [ ] **Step 1: Run the bench** `--only '^t8xy_'` — all timeout.
- [ ] **Step 2: Implement.**
- [ ] **Step 3: Run the bench** — all 17 `t8xy_*` match.
- [ ] **Step 4: Commit** MAME `cpu/nuon: Bilinear (xy) and (uv) addressing.`

### Task 3: Timing in the bench, then the Communication Bus

**Files:** Modify `mamebench.py`, `test_mamebench.py`; MAME `aries.h`, `aries.cpp`, `nuon.h`, `nuon.cpp`, `nuonmem.cpp`.

**Interfaces:**
- Bench: `compare()` gives timing tests a `timing` result: `derived` from `results._derive(spec, values_by_name)` for MAME, against the run's `derived`; each of `cycles_per_group`, `cycles_per_packet` within 2% (or both `None`). A timing test then has status `ok`, `diff` (first_diff names the figure) or, when MAME's stamps are `NO_REPLY`, `timing`.
- MAME: `nuon_aries2_device::comm_send(int from, u8 target, const u32 (&data)[4], u8 info)` returns whether the target took it; `nuon_mpe_device::comm_receive(u8 from, const u32 (&data)[4], u8 info)` returns false when full or disabled. MPE side: commctl bits 31 rx full, 30 rx disable, 23-16 source, 15 tx full, 14 tx failed, 13 retry, 12 lock, 7-0 target; a write to commxmit3 sends; a read of commrecv3 empties the buffer. A failed send with retry set is retried every tick.
- Device replies: to `{register, -, -, -}` from MPE n, target 65 answers `{0, value, 0, 0}` for `0x84` hcnt (54 MHz ticks within a 3432-tick line) and `0x8C` vcnt (line, wrapping at 525), computed from the sender's local time; target 69 answers `{0, 0, 0, 0}` for timers 0-3 (the player's timers did not count during the tests). Other registers: log and answer 0.

- [ ] **Step 1: Write the bench tests** `test_compare_timing_by_derived_figures` (hw `cycles_per_packet` 1.0, MAME stamps giving 1.01 → ok; 1.67 vs 1.0 → diff, `first_diff` names `cycles_per_packet`) and `test_compare_timing_without_stamps` (NO_REPLY stamps → `timing`).
- [ ] **Step 2: Run them** — fail. **Step 3: Implement** in `mamebench.py`. **Step 4: Run** — pass; commit nuon-probe `host: mame-bench compares timing tests by cycles per packet`.
- [ ] **Step 5: Run the bench** `--only '^(abs|add_rr|bra_)'` — status `timing` (no replies).
- [ ] **Step 6: Implement the Communication Bus and the two devices.**
- [ ] **Step 7: Run the same bench** — `abs_*`, `add_rr_*` ok (1.0); the `bra_*` taken forms diff (1.0 where the player has 3.0 and 1.67), which Task 4 fixes. Also `t8u_*`, the T3 functional tests still match.
- [ ] **Step 8: Commit** MAME `nuon/aries: The Communication Bus, with the video counters and timers on it.`

### Task 4: Cycle costs of taken branches

**Files:** Modify `nuon.cpp`.

**Interfaces:** A taken branch, jump or return costs two extra ticks; in the nop form those are the two dropped packets, otherwise they come after the two delay slots.

- [ ] **Step 1: Run the bench** `--only '^(bra_|flags_branch|jmp|jsr|rts)'` — record the diffs.
- [ ] **Step 2: Implement.**
- [ ] **Step 3: Run the bench** — `bra_delay_slots_*` 1.67, `bra_taken_nop_*`/`bra_always_nop_*` 3.0, `flags_branch_d0-3_*` 2.0/1.67/1.5/1.4, untaken forms 1.0.
- [ ] **Step 4: Commit** MAME `cpu/nuon: A taken branch costs two ticks.`

### Task 5: Second full run

- [ ] **Step 1: Run the whole bench.** Expected: T2 and T3 timing tests all ok except those that need caches, DMA or the Communication Bus to other MPEs.
- [ ] **Step 2: Add the run to `docs/mame-bench.md`** and the wiki's MAME bench section; commit nuon-probe `docs: the MAME bench's second full run`; push the wiki.
