# MAME MPE Core, Phase 3 (functional execution) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** MAME's NUON MPE device executes instructions, and a bench replays nuon-probe's tests in MAME and compares every value with the N501's.

**Architecture:** An interpreter in `nuon_mpe_device` decodes one instruction (a group of packets) at a time into a plain struct, executes every unit against the register state at the start of the packet, and commits results through a small write queue that models the measured one-packet lateness of loads and multiplies. The bench is host-side: Python pulls each test block out of the probe's link ELF, MAME's Lua console loads and runs it on an MPE of the `n501` machine, and Python compares the values with a hardware results file.

**Tech Stack:** MAME (C++17, `cpu_device`), MAME Lua scripting (`-autoboot_script`), Python 3 stdlib (nuon-probe host tools, unittest).

**Spec:** `docs/design/2026-12-06-mame-nuon-proposal.md` (Part 4 and Phase 3). Hardware facts: the MAME fork wiki's Hardware-Tests page and `docs/results/*.md`.

## Global Constraints

- No code, tables or text from Nuance (no open license). Semantics come from the VM Labs architecture manual, restated in our own words, and from probe measurements.
- No text copied from the VM Labs manuals into MAME source.
- No mention of AI in the MAME fork's code, comments or PR text. Commit trailers are allowed on the fork.
- MAME style: tabs, BSD-3-Clause header, `u32`/`s32` types, `LOGMASKED`, no exceptions for guest errors.
- Work on `~/sand/mame` branch `nuon-dev`, as `fixup!` commits only where they fix an earlier branch commit; new behaviour gets new commits. Build: `make SUBTARGET=n501 SOURCES=src/mame/samsung/dvd-n5xx.cpp USE_QTDEBUG=0 -j8`.
- Timing is phase 4. This plan's core costs one MAME cycle per packet and does not model stalls, caches, DMA, the Communication Bus or interrupts.
- nuon-probe commits carry no trailer.
- The hardware reference is `docs/results/2026-12-15-n501-run12.json` (probe 1.11).

## Review Focus

1. **Two units write one register in the same packet** (a load landing as an `mv_s` writes, at distance 0): the player raises `excepsrc` bit 4 and halts. Test: bench test `load_mv_d0_mpe1` reports `fault` with `excepsrc` 0x10 (Task 5).
2. **A taken branch with an ECU instruction in a delay slot**: that ECU instruction is ignored. Test: bench `flags_branch_*` T3 tests and `t8u_branch_conditions` match (Task 6).
3. **Reading a register another unit writes in the same packet** sees the old value; a load's result is still old in the next packet. Test: the T3 `load_use_d0_*`/`load_use_d1_*` hazard tests match (Task 5).
4. **A 32-bit immediate prefix** applies only to the instruction it starts. Test: T8 tests that use `mv_s #$C0FFEE00` match (Task 4).
5. **`st_s` to `cc` cannot set bits 9 and 10.** Test: `t8u_branch_conditions` reads back `$1FF` for `$7FF` (Task 5).

---

## File Structure

MAME (`~/sand/mame/src/devices/cpu/nuon/`):

- `nuon.h`, `nuon.cpp` — the device: state, run control (`mpectl`, `pcexec`), `execute_run`, the write queue, control register dispatch.
- `nuondecode.cpp` (new) — `nuon_mpe_device::decode()`: bytes at the PC into `instruction`. Encodings follow the table in `nuondasm.cpp`'s header comment.
- `nuonalu.cpp` (new) — ALU operations and flags.
- `nuonmem.cpp` (new) — MEM unit: loads, stores, `mv_s`/`mv_v`, control register access.
- `nuonflow.cpp` (new) — ECU (branches, `halt`) and RCU (`dec`, `addr`, `mvr`, `modulo`, `range`).
- `nuonmul.cpp` (new) — MUL unit.
- `scripts/src/cpu.lua` — add the new files under the `nuon` block.

nuon-probe (`~/nuon-probe`):

- `host/nuonprobe/mamebench.py` (new) — extract test blocks from the link ELF, write the Lua data file, run MAME, parse its output, compare with a results JSON.
- `host/nuonprobe/mame_bench.lua` (new) — runs in MAME: loads and runs each test, prints results.
- `host/nuonprobe/cli.py` — `mame-bench` command.
- `host/nuonprobe/gen_timing.py` — one new test, `harness_done` (Task 2).
- `host/tests/test_mamebench.py` (new).
- `docs/mame-bench.md` (new) — how to run it.

---

### Task 1: The bench, end to end, against a core that executes nothing

**Files:**
- Create: `host/nuonprobe/mamebench.py`, `host/nuonprobe/mame_bench.lua`, `host/tests/test_mamebench.py`, `docs/mame-bench.md`
- Modify: `host/nuonprobe/cli.py`

**Interfaces:**
- Produces:
  - `elf_symbols(path) -> dict[str, int]` and `elf_bytes(path, start, end) -> bytes` (ELF32 big-endian, stdlib `struct` only).
  - `bench_tests(elf, suite, only=None) -> list[dict]`: for each suite test on MPE 0-2 with a known entry, `{"name", "mpe", "entry", "code": bytes, "nvalues", "timeout_us"}`.
  - `write_lua_data(tests, path)`: a Lua file returning `{ {name=, mpe=, code="hex", nvalues=, frames=}, ... }`.
  - `run_mame(mame, rompath, data_lua, out_txt, seconds=600) -> list[str]`: runs `mame n501 -rompath R -video none -sound none -nothrottle -autoboot_script mame_bench.lua` with env `NUON_BENCH_DATA`, `NUON_BENCH_OUT`, `SDL_VIDEODRIVER=dummy`; returns the output lines.
  - `parse_output(lines) -> dict[name, {"status", "values": list[int]}]`. Output line format: `name status v0 v1 ...` in hex; status `ok`, `timeout` or `fault` (`fault` lines carry `excepsrc pcexec`).
  - `compare(bench, hw_results, suite) -> dict[name, {"status", "matched", "total", "first_diff"}]`, reading hardware values by the suite's value names.
  - CLI: `nuonprobe mame-bench --mame ~/sand/mame/n501 --rompath ~/sand/nuon/roms --elf build/link/probe.elf --suite build/link/suite.json --hw docs/results/2026-12-15-n501-run12.json [--only REGEX] [--out DIR]`, writing `DIR/bench.txt` and `DIR/compare.json` and printing a summary line per group.
- The Lua script, per test: clear `mpectl` go on all four MPEs (write `1` to `20500000`), clear 4 KB of data RAM from `20100000`, write `{0x40200000, 0x200000, 0x40400000, 0}` at `20100F00` (dump buffer, size, pixel buffer), copy the code to `20300000`, write the entry `20300000` to `pcexec` (`20500070`) and `2` to `mpectl`, then poll every emulated millisecond (`emu.register_periodic`) until `20100FFC` reads `444F4E45` (ok), `excepsrc` (`20500010`) is non-zero (fault), or the timeout passes (timeout). On ok it prints `nvalues` words from `20100000`. Device tags: `:nuon:mpe0` to `:nuon:mpe3`, space `program`.

- [ ] **Step 1: Write `test_mamebench.py`**: `test_elf_symbols_find_a_test_block` (`_t8_add` and `_t8_add_end` exist in `build/link/probe.elf`, end > start), `test_bench_tests_take_blocks_by_entry` (the `t8_add` test's `code` length equals end − start, `nvalues` equals the suite's value count), `test_parse_output` (`"t8_add ok 1 a"` gives values `[1, 10]`; a `fault 10 20300014` line gives status `fault`), `test_compare_reads_values_by_name` (a hardware results dict whose JSON keys are in sorted order still compares value by value in suite order).
- [ ] **Step 2: Run** `cd host && python3 -m unittest tests.test_mamebench` — expect failures (module missing).
- [ ] **Step 3: Implement `mamebench.py`, `mame_bench.lua`, the CLI command and `docs/mame-bench.md`.**
- [ ] **Step 4: Run the unit tests** — expect PASS.
- [ ] **Step 5: Run the bench** with `--only '^t8_add$'` against the current `n501` build — expect the line `t8_add timeout` (the core runs nothing yet) and a compare entry with status `timeout`.
- [ ] **Step 6: Commit** (nuon-probe): `host: mame-bench runs the probe's tests in MAME and compares them with a hardware run`.

### Task 2: Run control, fetch, `nop` and `halt`

**Files:**
- Create: `src/devices/cpu/nuon/nuondecode.cpp`
- Modify: `nuon.h`, `nuon.cpp`, `scripts/src/cpu.lua`; nuon-probe `host/nuonprobe/gen_timing.py`

**Interfaces:**
- Produces (in `nuon_mpe_device`):
  - `struct unit_op { u16 kind; u8 a, b, c; u32 imm; }` with `kind == 0` meaning no operation.
  - `struct instruction { u32 length; unit_op alu, mem, mul, rcu, ecu; bool dec_rc0, dec_rc1; bool halt; bool nop_form; }`.
  - `u32 decode(offs_t pc, instruction &insn)` — returns `insn.length` in bytes. Lengths follow the packet rules in `nuondasm.cpp` (16-bit packets, `1001` 32-bit packets, the `10001` 32-bit prefix). An encoding not yet executed sets `kind = UNIMPLEMENTED` and logs once per PC under `LOG_UNIMPL`.
  - Run state: `bool m_go` (mpectl bit 1, read back as bit 1), `m_excepsrc` at `20500010` (bit 0 set by `halt`), `pcexec` (`20500070`) readable, and writable while halted to set the next fetch address; `pcfetch` (`20500050`) reads the same address until fetch timing exists.
  - `mpectl` writes: bit 1 sets go, bit 0 clears it, bit 13 resets the MPE (registers cleared, go clear). Reset leaves every MPE halted except MPE 0, which starts at `20200000` (the measured boot path), unless `set_start_halted()` is configured.
- Adds to nuon-probe: a test `harness_done_mpe1` (group 0, MPE 1, `values = []`, body empty: only `test_done`).

- [ ] **Step 1: Add `harness_done` to the generator** with a `test_gen_timing` assertion that its block holds only the `test_done` lines; rebuild the link build.
- [ ] **Step 2: Run the bench** `--only '^harness_done'` — expect `timeout`.
- [ ] **Step 3: Implement run control, `decode()` lengths for every packet class, and execution of `nop`, `halt`, and of the three instructions in `test_done` (`mv_s #imm,rN` with its prefix, `st_s rN,(rM)` to local RAM).** Keep `execute_run` consuming one cycle per instruction.
- [ ] **Step 4: Build MAME and run the bench** `--only '^harness_done'` — expect `ok`. Also run it with `--only '^t8_add$'` — expect `timeout` or `fault`, never a crash, and an `UNIMPLEMENTED` log line naming the first unknown packet when run with `-log`.
- [ ] **Step 5: Commit** both repos: MAME `cpu/nuon: Fetch and decode instructions; run control through mpectl and pcexec.`

### Task 3: The write queue and register file

**Files:** Modify `nuon.h`, `nuon.cpp`.

**Interfaces:**
- Produces:
  - Register indices for the queue: `REG_R0..REG_R31` (0-31), then control registers by their `20500000`-relative slot (`cc`, `rc0`, `rc1`, `rx`, `ry`, `ru`, `rv`, `rz`, `sp`, `acshift`, `svshift`, `xyctl`, `uvctl`, `xyrange`, `uvrange`, `linpixctl`, `clutbase`).
  - `void queue_write(u32 reg, u32 value, int late)` — `late` 0 commits at the end of this instruction, 1 at the end of the next. Two writes to one general register landing on the same tick from different units raise `excepsrc` bit 4 (mem port) or bit 5 (mul port) and halt, as measured (`load_mv_d0`).
  - `u32 read_reg(u32 reg) const` — the value at the start of the current instruction.
  - `void commit_writes()` — called once at the end of each instruction.

- [ ] **Step 1: Run the bench** `--only '^(load_mv_d|load_load|load_use_d)'` and record the current failures.
- [ ] **Step 2: Implement the queue** and route Task 2's `mv_s`/`st_s` through it.
- [ ] **Step 3: Run the same bench** — `load_mv_d0_*` must now report `fault` with `excepsrc` 0x10 once loads exist (Task 5); for now confirm no regressions in `harness_done`.
- [ ] **Step 4: Commit** MAME: `cpu/nuon: Commit results through a write queue, with loads and multiplies one packet late.`

### Task 4: ALU

**Files:** Create `nuonalu.cpp`; modify `nuondecode.cpp`, `nuon.h`.

**Interfaces:**
- Produces: `void execute_alu(const unit_op &op)` covering every ALU encoding in the `nuondasm.cpp` table (add, sub, addwc, subwc, cmp, cmpwc, and, or, eor, not, ftst, btst, bits, butt, asl, asr, lsl, lsr, rot, as, ls, neg, abs, msb, sat, copy, and the vector add_sv/sub_sv/add_p/sub_p), with 16-bit, 32-bit and prefixed immediates.
- Flags in `cc`: bit 0 Z, 1 C, 2 V, 3 N, 4 MV, as the manual defines them per instruction; ALU flags are ready to the next instruction.

- [ ] **Step 1: Run the bench** `--only '^t8_(?!mul|addm|subm)'` and `'^t8v_(add|sub)'` — record mismatches.
- [ ] **Step 2: Implement** decode and execution for the ALU encodings.
- [ ] **Step 3: Run the bench** — every value of those tests matches run 12. Any mismatch is either fixed or written into `docs/mame-bench.md` with the hardware value and the reason.
- [ ] **Step 4: Commit** MAME: `cpu/nuon: Execute the ALU unit.`

### Task 5: MEM unit and control registers

**Files:** Create `nuonmem.cpp`; modify `nuondecode.cpp`, `nuon.cpp`.

**Interfaces:**
- Produces: `void execute_mem(const unit_op &op)` for `ld_s`, `ld_v`, `ld_b`, `ld_w`, `ld_sv`, `st_s`, `st_v`, `st_sv`, `mv_s`, `mv_v`, `ld_s`/`st_s` of control registers by name, with absolute, register-indirect and index forms. Loads are `late = 1`. A load from a hole in the local map raises `excepsrc` bit 7 and halts (measured: data ROM past 16 KB, tag RAM past 1 KB, local RAM past its size).
- `st_s` to `cc` keeps bits 9 and 10 (`cf0`, `cf1`) as they were; `rc0`/`rc1` are 16 bits.

- [ ] **Step 1: Run the bench** `--only '^(t8_|load_|ld_|st_|window_|dtrom_ld|ctl_load)'` — record mismatches.
- [ ] **Step 2: Implement.**
- [ ] **Step 3: Run the bench** — the T8 scalar tests and `window_*` match run 12 (including the 58 faults); `load_mv_d0_*`, `vec_load_mv_d0_*`, `ctl_load_mv_d0_*` fault with `excepsrc` 0x10; `t8u_branch_conditions` reads `cc` `$1FF` after writing `$7FF`.
- [ ] **Step 4: Commit** MAME: `cpu/nuon: Execute the MEM unit; local loads past the end of a memory fault.`

### Task 6: ECU and RCU

**Files:** Create `nuonflow.cpp`; modify `nuondecode.cpp`.

**Interfaces:**
- Produces: `void execute_ecu(const unit_op &op)` (`bra`, `jmp`, `jsr`, `rts`, `rti` as a logged no-op until interrupts exist, `halt`) with the 29 condition codes; `void execute_rcu(const unit_op &op)` (`dec rc0`/`rc1` saturating at 0, `addr` adding its operand unshifted, `mvr`, `modulo` correcting once, `range`, with `modmi` `$100` and `modge` `$80` flags).
- Branch rule: a taken branch without `nop` executes the next two instructions, then the target; ECU operations in those two are ignored. A taken `nop` form executes nothing for two cycles, then the target. Offsets are from the instruction after the branch. `jsr` saves the address three instructions on, or one on for the `nop` form, in `rz`.

- [ ] **Step 1: Run the bench** `--only '^(t8u_|flags_branch|modulo)'` — record mismatches.
- [ ] **Step 2: Implement.**
- [ ] **Step 3: Run the bench** — all of them match run 12.
- [ ] **Step 4: Commit** MAME: `cpu/nuon: Execute the ECU and RCU units, with delay slots.`

### Task 7: MUL unit

**Files:** Create `nuonmul.cpp`; modify `nuondecode.cpp`.

**Interfaces:**
- Produces: `void execute_mul(const unit_op &op)` for `mul` (with its shift forms), `mul_sv`, `mul_p`, `dotp`, `addm`, `subm`; results `late = 1`.

- [ ] **Step 1: Run the bench** `--only '^(t8_(mul|addm|subm)|t8v_(mul|dotp)|mul_|dotp)'` — record mismatches.
- [ ] **Step 2: Implement.**
- [ ] **Step 3: Run the bench** — all match run 12, including the T3 `mul_*_use_d*` and `dotp_alu_d*` hazard results.
- [ ] **Step 4: Commit** MAME: `cpu/nuon: Execute the MUL unit.`

### Task 8: Whole-suite report

**Files:** Modify nuon-probe `docs/mame-bench.md`; MAME wiki page `Hardware-Tests` gets a "MAME bench" section.

- [ ] **Step 1: Run the bench over the whole link suite** (no `--only`) with a 1200 s limit.
- [ ] **Step 2: Write the table into `docs/mame-bench.md`**: per group, tests matched / run, and the list of groups left for phase 4 (timing values, caches, DMA, Communication Bus, interrupts, pixel and bilinear ops).
- [ ] **Step 3: Commit** nuon-probe `docs: the MAME bench's first full run`; push the wiki.
