# MAME MPE Core, part 4 (caches) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** MPEs 0 and 3 reach memory outside their local windows through their data and instruction caches, as the player's do, so the probe's cache tests match in function and timing.

**Architecture:** A data cache and an instruction cache in `nuon_mpe_device`, configured by `dcachectl` and `icachectl` (ways, way size, block size, as the manual lays out). Tags live in the tag RAMs the map already has; lines live in the MPE's own data or instruction RAM, as measured. Fills and write-backs go through the Aries device's Main Bus or Other Bus. Costs are added to the MPE's cycle count.

**Tech Stack:** MAME C++17, MAME Lua, Python 3 stdlib.

**Spec:** `docs/design/2026-12-06-mame-nuon-proposal.md` (Part 4, Phase 4); facts: Hardware-Tests wiki, "Caches and memory".

## Global Constraints

- No code, tables or text from Nuance; manual semantics in our own words, and measurements. No AI mention in MAME; trailers on the fork only.
- MAME style; `nuon-dev`; the n501 build.
- Reference run 12; timing within 2%.

## Review Focus

1. **The replacement pointer is one field for the whole cache** (`dcachectl` 13-12), moved by any hit or fill; a miss fills the way after it. Test: `dctag_sets`, `dctag_sets_rand` (Task 2).
2. **A store miss allocates one access late**, with `dcachectl` bit 29 set meanwhile; the line then is dirty. Test: `dctag_store` (Task 2).
3. **Dirty bits:** bit 1 on any store, bit 4 when the upper 16 bytes are written. Test: `dctag_dirty` (Task 2).
4. **DMA does not see or update the cache.** Test: `store_policy` (Task 2).
5. **Lines live in local RAM**, so a fill overwrites what was there. Test: `icache_mpe0` (Task 4) and the stale half of `irom_dma_*` (Task 2).

---

## File Structure

- MAME `src/devices/cpu/nuon/nuoncache.cpp` (new): data and instruction cache lookups, fills, write-backs; `nuon.h`, `nuon.cpp` (`dcachectl`/`icachectl`, fetch path), `nuonmem.cpp` (loads and stores outside local memory); `aries.cpp` (bus access for the MPEs: `bus_read`, `bus_write`).
- nuon-probe `mame_bench.lua`: MPE 0's cache control registers as the BIOS leaves them (`dcachectl` 0x211, `icachectl` 0x32), set once at the start.

---

### Task 1: The bench sets up MPE 0's caches as the BIOS does

- [ ] Lua writes `dcachectl` `0x211` and `icachectl` `0x32` on MPE 0 before the first test (run 12's `config_mpe0`). Commit nuon-probe `host: mame-bench sets MPE 0's caches up as the BIOS does`.

### Task 2: The data cache

**Interfaces:**
- `nuon_aries2_device::bus_read(bool other_bus, u32 addr)` and `bus_write(...)` for the MPEs; an address belongs to the Main Bus from `40000000` to `7fffffff` and to the Other Bus from `80000000` up.
- `u32 nuon_mpe_device::dcache_load(u32 addr, int bytes)`, `void dcache_store(u32 addr, u32 data, int bytes)`: sets = way size / block size; set = (addr / block) mod sets; tag word = line address | valid (bit 0) | dirty (bit 1) | upper half written (bit 4); way w, set s at tag RAM `20400000 + w × 100 + s × 4` and data at `20100000 + w × way size + s × block`. Hit: the way moves the pointer. Miss: write back the victim in way (pointer + 1) mod ways if dirty, fill it, point at it. A store miss leaves the tags alone and sets `dcachectl` bit 29 and the pointer, and the fill and the store land at the MPE's next cacheable access (or the next tick).
- Loads and stores outside local memory go through the data cache on an MPE whose `dcachectl` gives ways (MPEs 0 and 3); elsewhere they log as before.

- [ ] **Step 1: Run the bench** `--only '^(dctag|store_policy|load_alloc|store_alloc|evict|irom_dma)'` — record.
- [ ] **Step 2: Implement.** **Step 3: Run** — `dctag_*` and `store_policy` match; `irom_dma_*` too, if the stale buffer now matches.
- [ ] **Step 4: Commit** MAME `cpu/nuon: MPE data cache.`

### Task 3: Data cache timing

Hits cost one tick per way searched past the first, the search starting at the way last hit; a miss adds a fill cost per bus, fitted to run 12 (`main_r65536_s32+`, `system_r65536_s32+`: about 48 and 74 ticks), and a dirty write-back its own. Tests: `ways_*`, `trace_*`, `replace_*`, `main_r*`, `system_r*`, `cold_lines`, `load_alloc`, `store_alloc`.

- [ ] Run, fit, implement, run — within 2%. Commit MAME `cpu/nuon: Data cache timing.`

### Task 4: The instruction cache

Fetches outside local memory on an MPE with `icachectl` ways: direct-mapped lines of the block size kept in instruction RAM at `20300000 + (addr mod way size)`; itags one word per line, address | valid; a miss fetches the line by the address's bus, costing about 63 ticks (Main Bus). Test: `icache_mpe0`.

- [ ] Run, implement, run. Commit MAME `cpu/nuon: MPE instruction cache.`

### Task 5: Fourth full run

- [ ] Whole bench; write it up in `docs/mame-bench.md` and on the wiki; commit; push.
