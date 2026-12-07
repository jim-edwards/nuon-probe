# Probe disc v1 Implementation Plan

Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the first burnable NUON probe disc (automatic suite and
resident monitor) and the host tools that turn its S/PDIF and component-video
output into results JSON.

**Architecture:** The disc is one COFF linked from a C framework (mgcc) and
llama-assembly tests, packed into `NUON.CD`. It reports through two channels
set up with BIOS calls: an audio DMA ring that carries framed 32-bit words,
and a framebuffer showing a status area and data cells. The host side is a
stdlib-only Python package, `nuonprobe`, with decoders, the suite generator,
results and comparison. Nuance is the end-to-end smoke environment: the
libretro runner's `--wav` output and nuance-cli screenshots act as synthetic
captures.

**Tech Stack:** VM Labs SDK (`~/nuance-playtest/sdk/nuon-sdk`: mgcc, llama,
vmld, vmstrip, coffpack, gmake, `CreateNuonCD.exe` under WINE), Python 3.15
stdlib only (`unittest`, `zlib`, `wave`, `tomllib`, `struct`), ffmpeg,
arecord. Nuance builds: `~/NuanceResurrection/build-port/nuance-libretro-runner`
with `build-port-libretro/nuance_libretro.so`, and `build-testing/nuance-cli`.

**Spec:** `docs/design/2026-12-06-mame-nuon-proposal.md` (Part 1, Part 3,
Phase 1).

## Global Constraints

- New files are BSD-3-Clause, copyright Jim Edwards, so code and findings can move into MAME.
- No text copied from the VM Labs manuals. Facts only, written in our own words, with the manual section cited.
- No mention of AI in commits, code, comments or docs.
- Host Python uses the standard library only. Images go through ffmpeg (`-f rawvideo -pix_fmt gray`).
- `NUON.CD` must be 4.5 MB (4,718,592 bytes) or smaller. The build fails above that.
- The automatic suite only reads unknown registers and never writes them.
- Every result is sent the moment it is produced.
- Each timing test reports raw counter values. Cycle numbers are computed on the host, never on the disc.
- Disk space on this machine is about 1.9 GB. Keep build outputs under `build/` and out of git.

## Review Focus

1. **A capture that starts mid-stream or mid-frame.** The decoder must resync on the next sync word and never report a partial frame. Test: `test_frames.FrameDecoderTest.test_starts_mid_frame` (Task 2).
2. **S/PDIF that is not bit-exact** (resampled, attenuated, dithered or channel-swapped). The channel test reports which, the decoder does not emit results from that channel, and the video path still works. Tests: `test_pcm.ChannelTestTest.test_attenuated`, `test_resampled` and `test_swapped` (Task 3).
3. **A test that hangs the player.** Every earlier result must already be decodable, the status area must show the hung test's id, and the skip list on the next boot must skip it. Tests: `test_runner_nuance.test_hang_leaves_earlier_results` (Task 6), plus the skip-list step in Task 6.
4. **Analogue video noise, scaling and level shifts** (a 720x480 frame captured at 1920x1080, black at 16 rather than 0, noise of ±20). Pages must decode or be rejected by CRC, and the same page shown over many frames must be reported once. Tests: `test_video.CellDecodeTest.test_scaled_noisy_capture` and `test_duplicate_pages` (Task 4).
5. **A dump read that faults or hangs an MPE.** The result records the failure and the suite continues. Test: `test_dumps.test_fault_is_recorded` (Task 11) against a region marked `expect_fault` in Nuance.

---

## File structure

```
LICENSE                         BSD-3-Clause
Makefile                        top level: disc, host checks, smoke runs
probe/Makefile                  SDK build of probe.cof and NUON.CD
probe/src/main.c                boot sequence and suite loop
probe/src/out_audio.c/.h        audio DMA ring, word output
probe/src/frame.c/.h            frame encoder and CRC-32
probe/src/screen.c/.h           status area and data-cell pages
probe/src/font8x8.c             8x8 public-domain font
probe/src/mpe.c/.h              running test code on an MPE, collecting results
probe/src/monitor.c/.h          resident monitor
probe/src/dumps.c/.h            guarded region reads
probe/asm/timing.i              shared timing macros (timebase reads)
probe/asm/t*.s                  hand-written tests per group
suite/t0_identity.toml ...      test definitions, one file per group
host/nuonprobe/__init__.py
host/nuonprobe/frames.py        frame format, CRC, stream decoder
host/nuonprobe/pcm.py           WAV/raw PCM to words, channel test check
host/nuonprobe/video.py         page render (for tests) and capture decode
host/nuonprobe/suite.py         TOML loader and generator
host/nuonprobe/results.py       results JSON and cycle computation
host/nuonprobe/nuance.py        smoke runs in Nuance
host/nuonprobe/link.py          monitor protocol (host side)
host/nuonprobe/cli.py           capture, decode, compare, power hooks
host/tests/test_*.py            unittest suites
lab.toml.example                capture devices and power commands
docs/burning.md                 build, burn and capture checklist
```

## Shared formats (decided here, used by several tasks)

**Word stream.** The audio is 16-bit stereo. One stereo sample is one 32-bit
word: left = bits 31-16, right = bits 15-0.

**Frame.** All fields are 32-bit words.

| Word | Content |
|------|---------|
| 0 | sync `0x4E50524F` ("NPRO") |
| 1 | `seq` (bits 31-16), `type` (bits 15-8), `flags` (bits 7-0) |
| 2 | payload length in words, `n` (at most 1024) |
| 3 .. 3+n-1 | payload |
| 3+n | CRC-32 (zlib) over words 1 .. 3+n-1, serialised big-endian |

Idle time is filled with `0x00000000`. `seq` counts frames mod 65536.

**Frame types.**

| Type | Name | Payload |
|------|------|---------|
| `0x01` | CHANNEL_TEST | the 512-word channel pattern |
| `0x02` | RUN_HEADER | disc version (u32), boot nonce (u32), suite hash (u32), sample rate (u32) |
| `0x10` | RESULT | test id (u32), status (u32: 0 ok, 1 fault, 2 skipped, 3 timeout), values... |
| `0x11` | DUMP_CHUNK | region id (u32), byte offset (u32), data words... |
| `0x12` | LOG | ASCII text packed big-endian, zero-padded |
| `0x20` | MONITOR_REPLY | request id (u32), reply words... |
| `0x7F` | RUN_END | results sent (u32), results skipped (u32) |

**Channel pattern (512 words).** Words 0-31: walking one (`1<<i`). Words
32-63: walking zero. Words 64-127: `i * 0x01010101`. Words 128-511: xorshift32
starting from seed `0x2545F491`. This is defined once in `frames.py`
(`channel_pattern()`) and once in `frame.c`, and a test checks they match.

**Data cells (video fallback and cross-check).** The framebuffer is
720x480. Each page is a grid of 8x8-pixel cells, black or white, inside a
16-pixel quiet border. The four corners hold 3x3-cell finder squares. The
area is 86 columns by 54 rows, so 4644 cells, minus the finders. The page
carries `page_seq` (u16), `len` in bytes (u16), payload, and CRC-32. The
payload is the same frame bytes as the audio stream, so one decoder handles
both. The top 64 lines are the text status area; data cells start below it.
Task 4 may reduce the cell count if the status area does not fit; record the
final numbers in `video.py` constants.

**Test ids.** u32: group number in bits 31-24 (T0 = 0 ... T9 = 9), index in
bits 15-0.

**Results JSON** (`results/<run_id>/results.json`):
`{"run_id", "captured", "disc_version", "suite_hash", "player": "DVD-N501",
"chip": "Aries 2 (MMP-L3C)", "channel": {"spdif": "exact|not_exact|absent",
"video": "ok|absent"}, "tests": {"<name>": {"id", "status", "values": {...},
"derived": {...}}}, "dumps": {"<region>": {"file", "bytes", "covered"}}}`.

---

### Task 1: Toolchain, repo skeleton and a booting disc

**Files:**
- Create: `LICENSE`, `.gitignore`, `Makefile`, `probe/Makefile`, `probe/src/main.c`, `host/nuonprobe/__init__.py`, `host/tests/__init__.py`, `host/tests/test_build.py`

**Interfaces:**
- Produces: `make disc` → `build/probe.cof`, `build/NUON.CD`; `make check` runs `python3 -m unittest discover -s host/tests -t host`; `make smoke` runs the disc in Nuance. `SDK` variable defaults to `~/nuance-playtest/sdk/nuon-sdk`.

- [ ] **Step 1: Write `test_build.py`.** `test_nuon_cd_exists_and_fits` asserts `build/NUON.CD` exists and is at most 4,718,592 bytes. `test_cof_runs_in_nuance` runs nuance-cli on `build/probe.cof` for 120 frames with a screenshot, and asserts the screenshot is not a single flat colour. Skip both with a clear message if the SDK or Nuance builds are missing.
- [ ] **Step 2: Run `make check`.** Expected: the test fails because `build/NUON.CD` is missing.
- [ ] **Step 3: Implement the build.** `probe/Makefile` sources `env.sh` and uses the SDK's `mgcc`/`vmld` rules (copy the pattern from `vmlabs/sample/Hello-World`), then `vmstrip -F`, `coffpack`, `CreateNuonCD` (the SDK's WINE wrapper), and a size check. `main.c` sets up a 720x480 NTSC 16-bit framebuffer through the BIOS video calls and fills it with a recognisable test card.
- [ ] **Step 4: Run `make disc && make check`.** Expected: both tests pass. If CreateNuonCD does not run under WINE, stop and report the error. That blocks the burn, not the rest of the plan.
- [ ] **Step 5: Commit** "probe: SDK build of a booting disc and host test scaffolding".

### Task 2: Frame format and stream decoder (host)

**Files:**
- Create: `host/nuonprobe/frames.py`, `host/tests/test_frames.py`

**Interfaces:**
- Produces: `SYNC = 0x4E50524F`; `crc32_words(words: list[int]) -> int`; `encode_frame(seq: int, type: int, payload: list[int], flags: int = 0) -> list[int]`; `channel_pattern() -> list[int]`; `@dataclass Frame(seq, type, flags, payload, offset)`; `class FrameDecoder: feed(words: Iterable[int]) -> list[Frame]`, `.stats -> dict(crc_errors, resyncs, seq_gaps)`.

- [ ] **Step 1: Write the tests.** `test_roundtrip` (encode three frames, decode them back exactly). `test_crc_error_rejected` (flip one payload bit: no frame, `crc_errors == 1`). `test_starts_mid_frame` (drop the first 5 words: only the later frames decode, no partial frame). `test_garbage_between_frames` (2,000 random words between frames: both decode, `resyncs >= 1`). `test_seq_gap_counted` (seq 1 then 3: `seq_gaps == 1`). `test_length_over_limit_rejected` (length 5000 is treated as a false sync). `test_channel_pattern_known_values` (words 0, 31, 32, 64 and 128 have the values in the format table).
- [ ] **Step 2: Run** `python3 -m unittest host.tests.test_frames` from the repo root with `PYTHONPATH=host`. Expected: ImportError.
- [ ] **Step 3: Implement `frames.py`** to the shared format above.
- [ ] **Step 4: Run the tests.** Expected: all pass.
- [ ] **Step 5: Commit** "host: frame format and stream decoder".

### Task 3: Audio output on the disc and the PCM channel check

**Files:**
- Create: `probe/src/frame.c/.h`, `probe/src/out_audio.c/.h`, `host/nuonprobe/pcm.py`, `host/nuonprobe/nuance.py`, `host/tests/test_pcm.py`, `host/tests/test_audio_nuance.py`
- Modify: `probe/src/main.c`

**Interfaces:**
- Consumes: `frames.encode_frame`, `channel_pattern`, `FrameDecoder` (Task 2).
- Produces (disc): `void out_init(void)` (BIOS `AudioSetSampleRates`, `AudioSetChannelMode`, `AudioSetDMABuffer`, picking 48 kHz if offered, else 44.1 kHz); `void out_frame(int type, const uint32_t *payload, int n)`; `uint32_t frame_crc32(const uint32_t *w, int n)`.
- Produces (host): `words_from_wav(path) -> list[int]`; `words_from_raw(path) -> list[int]` (S16_LE stereo); `check_channel(words) -> ChannelReport(exact: bool, swapped: bool, offset: int, reason: str)`; `nuance.run_audio(cof, frames, wav_out) -> Path`; `nuance.run_shot(cof, frames, png_out) -> Path` (used from Task 4 on).

- [ ] **Step 1: Write `test_pcm.py`.** It builds synthetic captures from `encode_frame(CHANNEL_TEST, channel_pattern())` with 10,000 leading zero words. `test_exact` gives `exact=True, offset=10000`. `test_attenuated` (samples × 0.5) gives `exact=False` with reason "scaled". `test_resampled` (linear resample 48k→44.1k) gives `exact=False`. `test_swapped` (L and R swapped) gives `exact=True, swapped=True`, and decoding with the swap applied yields the frame. `test_wav_and_raw_agree` (same data written as WAV and raw decodes the same).
- [ ] **Step 2: Run it.** Expected: ImportError.
- [ ] **Step 3: Implement `pcm.py`.**
- [ ] **Step 4: Run it.** Expected: pass.
- [ ] **Step 5: Implement the disc side.** `frame.c` must match `frames.py`. `out_audio.c` keeps a ring of at least 2 seconds and blocks when it is full. `main.c` sends CHANNEL_TEST three times, then RUN_HEADER.
- [ ] **Step 6: Write `test_audio_nuance.py`.** `test_channel_frames_in_nuance` runs the disc in Nuance for 600 frames with `--wav`. It asserts that `check_channel` finds the pattern and that a RUN_HEADER decodes with the build's disc version. If Nuance's audio path is not bit-exact, the test records the reason, asserts only that the pattern was located, and is marked `expectedFailure` with that reason in the docstring.
- [ ] **Step 7: Run `make disc && make check`.** Expected: pass, or the documented expected failure.
- [ ] **Step 8: Commit** "probe: framed output over audio, host PCM decoding".

### Task 4: Status screen and data-cell pages

**Files:**
- Create: `probe/src/screen.c/.h`, `probe/src/font8x8.c`, `host/nuonprobe/video.py`, `host/tests/test_video.py`, `host/tests/test_video_nuance.py`
- Modify: `probe/src/main.c`, `probe/src/out_audio.c` (mirror frames to pages)

**Interfaces:**
- Consumes: frame bytes from Task 2.
- Produces (disc): `screen_init()`, `screen_status(const char *line, int row)` (rows 0-7 of the status area), `screen_page(const uint8_t *bytes, int n, uint16_t page_seq)`.
- Produces (host): `render_page(payload: bytes, page_seq: int) -> GrayImage` (720x480, for tests); `decode_frames_from_video(path) -> list[Page]` (through ffmpeg rawvideo gray); `decode_image(img: GrayImage) -> Page | None`; `GrayImage(width, height, pixels: bytes)`; `@dataclass Page(page_seq: int, payload: bytes)`.

- [ ] **Step 1: Write `test_video.py`.** `test_clean_roundtrip` (render, then decode the same payload). `test_scaled_noisy_capture` (scale to 1920x1080 nearest, black at 16, white at 235, ±20 noise from a seeded generator: decodes). `test_offset_capture` (shift 7 px right, 5 px down: decodes). `test_corrupted_rejected` (invert 30 cells: `None`). `test_duplicate_pages` (the same page in 30 consecutive frames: `decode_frames_from_video` returns it once).
- [ ] **Step 2: Run it.** Expected: ImportError.
- [ ] **Step 3: Implement `video.py`.** Locate the finder squares by thresholding at the midpoint between the darkest and brightest 1% of pixels, map the grid with the affine transform from the finders, and sample each cell's centre 4x4 pixels.
- [ ] **Step 4: Run it.** Expected: pass.
- [ ] **Step 5: Implement the disc side.** `font8x8.c` is the public-domain font8x8 basic set, with its notice kept. Status rows show: disc version, current test id and name, results sent, CRC of the last result, and channel state.
- [ ] **Step 6: Write `test_video_nuance.py`.** `test_page_from_nuance_screenshot` takes a nuance-cli screenshot after the disc shows its first page, and decodes it to the RUN_HEADER frame.
- [ ] **Step 7: Run `make disc && make check`.** Expected: pass.
- [ ] **Step 8: Commit** "probe: status screen and data-cell pages, host video decoding".

### Task 5: Suite definitions and generator

**Files:**
- Create: `host/nuonprobe/suite.py`, `host/tests/test_suite.py`, `suite/t0_identity.toml` (two placeholder tests)
- Modify: `probe/Makefile` (generate `build/suite_table.s`, `build/suite.json`)

**Interfaces:**
- Produces: TOML schema `[[test]]` with `id` (int), `name` (str), `group` (0-9), `mpe` (0-3, or `"self"`), `entry` (asm label), `values` (list of value names, in emission order), `kind` (`"timing" | "functional" | "dump" | "identity"`), `risk` (0 safest to 9), and optional `params` (table), `expect_fault` (bool: Nuance runs expect status 1) and `nuance_only` (bool: left out of the burned disc). `load_suite(dir) -> Suite`; `Suite.ordered() -> list[Test]` sorted by (`risk`, `group`, `id`); `Suite.hash() -> int` (CRC-32 of the canonical JSON); `generate_table(suite, out_s)`; `generate_json(suite, out_json)`.

- [ ] **Step 1: Write `test_suite.py`.** `test_duplicate_id_rejected`, `test_unknown_kind_rejected`, `test_ordering_by_risk`, `test_hash_stable_across_key_order`, `test_generated_table_assembles` (runs `llama` on the generated file and asserts exit 0; skipped without the SDK).
- [ ] **Step 2: Run it.** Expected: ImportError.
- [ ] **Step 3: Implement `suite.py`.** The table is an array of {id, entry address, mpe, number of values, flags}, ordered as in `ordered()`.
- [ ] **Step 4: Run it.** Expected: pass.
- [ ] **Step 5: Commit** "host: suite definitions and table generator".

### Task 6: Suite runner on the disc

**Files:**
- Create: `probe/src/mpe.c/.h`, `probe/asm/timing.i`, `host/nuonprobe/results.py`, `host/tests/test_results.py`, `host/tests/test_runner_nuance.py`, `suite/t0_identity.toml` (replace placeholders: one that returns constants, one that loops forever and is marked `nuance_only`)
- Modify: `probe/src/main.c`

**Interfaces:**
- Consumes: the suite table (Task 5), `out_frame`, `screen_status`.
- Produces (disc): `int mpe_run_test(const suite_entry *t, uint32_t *values, int max_values, uint32_t timeout_us)`. For `mpe` other than self, it places the code with BIOS `MPEAllocSpecific`, `MPELoad` and `MPERun`, waits with `MPEWait` up to the timeout, and reads the values from that MPE's data RAM. The measured region runs with that MPE's interrupts masked. Timeout gives status 3. `timing.i` provides `TB_READ reg_hi, reg_lo`, which reads `vidVcnt` and `vidHcnt` as one 54 MHz-based timestamp. Task 7 replaces it if T1 finds a better source.
- Produces (host): `results.build(frames, suite_json) -> dict` in the results JSON shape; `results.save(dict, run_dir)`.
- Skip list: if controller 1 holds START during the first 2 seconds, the status area shows the test list, and the D-pad and A toggle skips. Skipped tests emit RESULT with status 2.

- [ ] **Step 1: Write the tests.** `test_results.test_build_maps_values` uses synthetic frames. `test_runner_nuance.test_results_arrive` runs the disc in Nuance and asserts the constants test returns its values and RUN_END counts match. `test_runner_nuance.test_hang_leaves_earlier_results` builds with the forever-loop test included: earlier results are present, the hung test's result has status 3, and the run continues to RUN_END.
- [ ] **Step 2: Run them.** Expected: fail.
- [ ] **Step 3: Implement the runner, `mpe.c` and `results.py`.**
- [ ] **Step 4: Run `make disc && make check`.** Expected: pass.
- [ ] **Step 5: Check the skip list by hand in Nuance.** Hold START at boot, skip the constants test, and confirm its RESULT has status 2. Note the result in the commit message.
- [ ] **Step 6: Commit** "probe: suite runner, timeouts, skip list and results JSON".

### Task 7: T0 identity and T1 timebase

**Files:**
- Create: `probe/asm/t0_identity.s`, `probe/asm/t1_timebase.s`, `suite/t0_identity.toml`, `suite/t1_timebase.toml`, `host/tests/test_derive_t1.py`
- Modify: `host/nuonprobe/results.py` (derivations for T1)

**Interfaces:**
- T0 values: `configa` and `configb` of each MPE, `MPEsAvailable` result, `MPEStatus` of each MPE, `intsrc` and `inten1` as the BIOS left them, `timerPre`, `timer0`-`timer2`, `vidHlen`, `vidVlen`, and a CRC plus the first 64 words of the BIOS main-memory area that Nuance's BIOS uses (addresses from `src/Bios.h` in NuanceResurrection, as facts only).
- T1 tests: for each candidate counter (`vidHcnt`/`vidVcnt`, `timerPre` read, `timer0` with prescale set to 0 on a timer the BIOS does not use, and the watchdog count if readable), read it twice back to back (read cost), then around a fixed 10,000-iteration loop on the same MPE, and report raw pairs.
- `derive_t1(values) -> {"counter": cycles_per_tick, "read_cost": ticks}`.

- [ ] **Step 1: Write `test_derive_t1.py`** with recorded synthetic values (for example, an Hcnt delta of 54,000 over a 1 ms timer interval gives 1.0 cycles per tick).
- [ ] **Step 2: Run it.** Expected: fail.
- [ ] **Step 3: Implement the tests and the derivations.**
- [ ] **Step 4: Run `make disc && make check`.** Expected: pass, and the Nuance run produces T0 and T1 results.
- [ ] **Step 5: Commit** "suite: T0 identity and T1 timebase".

### Task 8: T2 instruction timing and T3 hazards (generated)

**Files:**
- Create: `suite/t2_instructions.toml`, `suite/t3_hazards.toml`, `host/nuonprobe/gen_timing.py`, `host/tests/test_gen_timing.py`
- Modify: `probe/Makefile` (generated `build/t2_t3.s`)

**Interfaces:**
- TOML entry: `[[form]]` with `name`, `packet` (llama text of one packet, with `{a}`, `{b}` and `{c}` register placeholders), `repeat` (default 64), `mpes` (default all four), and for hazards `producer`, `consumer` and `distance` (a list of 0..6 packets of nops between them).
- `gen_timing.generate(forms) -> str` (llama source). Each form becomes one test per MPE: timestamp, `repeat` copies inside an `rc0` loop of 16, timestamp, then the same with the packet replaced by `nop` (overhead). Values: `t0_hi, t0_lo, t1_hi, t1_lo, o0_hi, o0_lo, o1_hi, o1_lo`.
- `results.derive_timing(values, repeat, loops, t1) -> cycles_per_packet` (float, rounded to 0.01).
- Coverage: each instruction class in the MPE instruction reference, in every packet width it supports (16/32/48/64-bit and prefixed); co-issue pairs for each pair of units (ALU, MUL, MEM, ECU, RCU); taken and untaken branches with and without delay-slot use; and hazard pairs for ALU→ALU, MUL→ALU, load→use, control-register write→read, at distances 0-6.

- [ ] **Step 1: Write `test_gen_timing.py`.** `test_generated_source_assembles` (llama exit 0 on a 3-form sample). `test_one_test_per_mpe`. `test_overhead_variant_uses_nop`. `test_derive_timing` (synthetic values give 1.00 and 3.00 cycles).
- [ ] **Step 2: Run it.** Expected: fail.
- [ ] **Step 3: Implement the generator and write the two TOML files** to the coverage list. Check every form against nuon-llvm's encoder (`~/nuon-llvm`) so that each packet assembles to the intended width.
- [ ] **Step 4: Run `make disc && make check`.** Expected: pass, the Nuance run completes all T2/T3 tests, and the disc stays under the size limit.
- [ ] **Step 5: Commit** "suite: T2 instruction timing and T3 hazards".

### Task 9: T4 memory and caches, T5 DMA

**Files:**
- Create: `probe/asm/t4_memory.s`, `probe/asm/t5_dma.s`, `suite/t4_memory.toml`, `suite/t5_dma.toml`, `host/tests/test_derive_t4_t5.py`
- Modify: `host/nuonprobe/results.py`

**Interfaces:**
- T4: local data RAM load/store cost; on MPEs 0 and 3, instruction and data cache hit and miss cost, line size (stride sweep 4-256 bytes), and associativity (conflict sweep, reading the tag RAMs after each access pattern); main-bus and other-bus single-word latency.
- T5: linear DMA main↔local and other↔local at 16, 64, 256 and 1024 bytes (latency and throughput); pixel DMA for each pixel type supported on Aries 2; two MPEs issuing at once; status-bit timing (poll from start to done).
- Derivations: `derive_cache(values) -> {line_bytes, ways, hit, miss}`, `derive_dma(values) -> {setup_cycles, bytes_per_cycle}`.

- [ ] **Step 1: Write the derivation tests** with synthetic sweeps (a step at 32 bytes means 32-byte lines).
- [ ] **Step 2: Run them.** Expected: fail.
- [ ] **Step 3: Implement the tests and derivations.**
- [ ] **Step 4: Run `make disc && make check`.** Expected: pass, and the Nuance run completes.
- [ ] **Step 5: Commit** "suite: T4 memory and caches, T5 DMA".

### Task 10: T6 communication bus, T7 interrupts, T8 functional edge cases

**Files:**
- Create: `probe/asm/t6_comm.s`, `probe/asm/t7_irq.s`, `probe/asm/t8_functional.s`, `suite/t6_comm.toml`, `suite/t7_irq.toml`, `suite/t8_functional.toml`, `host/tests/test_t8_reference.py`

**Interfaces:**
- T6: send-to-receive latency for every ordered MPE pair, with the receiver polling and with the receiver interrupt-driven; two senders to one receiver; send while the receiver's buffer is full (what happens to the second packet, and the retry timing).
- T7: latency from `timer` interrupt, communication-bus receive and software interrupt to the first handler instruction; nested priority order; the cost of the return instruction.
- T8: for each ALU, MUL and vector operation, 256 operand sets from xorshift32 seeded with `0xC0FFEE00 + opcode index`. Values: CRC-32 of all results and flags, plus the first 16 raw results and flags. Edge cases always included: 0, 1, -1, `0x7FFFFFFF`, `0x80000000`, shifts by -32..32.
- `test_t8_reference.py` checks that the host's reimplementation of xorshift32 and the operand order match the disc (from a Nuance run's raw values), so MAME can regenerate the same operands later.

- [ ] **Step 1: Write `test_t8_reference.py`.**
- [ ] **Step 2: Run it.** Expected: fail.
- [ ] **Step 3: Implement T6, T7 and T8.**
- [ ] **Step 4: Run `make disc && make check`.** Expected: pass. T8 results from Nuance are saved as `results/nuance-<date>/` for later comparison with the hardware.
- [ ] **Step 5: Commit** "suite: T6 communication bus, T7 interrupts, T8 functional cases".

### Task 11: T9 dumps

**Files:**
- Create: `probe/src/dumps.c/.h`, `suite/t9_dumps.toml`, `host/tests/test_dumps.py`
- Modify: `host/nuonprobe/results.py` (reassembly)

**Interfaces:**
- Regions (id, base, size): 1 instruction ROM `$20200000` 1 MB on each MPE; 2 data ROM `$20000000` 1 MB on each MPE; 3 data tags and 4 instruction tags on MPEs 0 and 3; 5 control-register space `$20500000`, read only, word by word, skipping registers whose reads have documented side effects (the list goes in `t9_dumps.toml` with the manual section for each); 6 the main-bus flash window; 7 the BIOS main-memory area.
- `dump_region(id, mpe, base, size)` reads through a guarded path: the reading MPE has an exception handler that records the faulting address and moves to the next 4 KB block. Each region first checks whether the data repeats with a short period (bus noise or mirroring). It emits DUMP_CHUNKs of 1024 words, then a RESULT with {bytes read, faulted blocks, mirror period}.
- Host: `results.reassemble_dumps(frames, run_dir)` writes `dumps/<region>-mpe<n>.bin` and a coverage map.

- [ ] **Step 1: Write `test_dumps.py`.** `test_reassembly_with_gaps` (chunks out of order with one missing: file plus coverage that shows the gap). `test_fault_is_recorded` (Nuance run with a region marked `expect_fault`: RESULT status 1 and the suite continues).
- [ ] **Step 2: Run it.** Expected: fail.
- [ ] **Step 3: Implement it.** Dumps run last (highest `risk`).
- [ ] **Step 4: Run `make disc && make check`.** Expected: pass.
- [ ] **Step 5: Commit** "suite: T9 guarded dumps and host reassembly".

### Task 12: Resident monitor

**Files:**
- Create: `probe/src/monitor.c/.h`, `host/nuonprobe/link.py`, `host/tests/test_link.py`
- Modify: `probe/src/main.c`

**Interfaces:**
- Wire: raw 32-bit words on controller port 2 (`ctrlCmd2`, `ctrlSData2`, `ctrlStat2`, `ctrlRData2`), bus half-period 27 system clocks (1 MHz) at first, changeable with a command. Requests from the host are frames (the same format as Task 2) read word by word. Replies go out both as MONITOR_REPLY frames over audio and back over the wire, so a one-way link still works.
- Commands (frame type values in the request): `0x40` PING (echoes payload); `0x41` READ (addr, words); `0x42` WRITE (addr, words...); `0x43` RUN (mpe, entry addr, max_us) returning MPE state; `0x44` STOP (mpe); `0x45` STATE (mpe) returning registers; `0x46` SET_CLOCK (half-period); `0x47` JUMP (addr), which hands control to an uploaded replacement monitor.
- Detection: after RUN_END, and at boot if controller 1 holds SELECT, the monitor polls port 2 every 100 ms. It shows "monitor: waiting" or "monitor: linked" in the status area.
- `link.py`: `encode_request(cmd, args) -> list[int]`; `decode_reply(frame) -> Reply`; `class Link(transport)` with `ping()`, `read(addr, n)`, `write(addr, words)`, `run(mpe, addr, max_us)`. The transport is an interface; a serial transport for the adapter comes with the adapter plan, and a loopback transport is used for tests.

- [ ] **Step 1: Write `test_link.py`.** Encode and decode round trips for every command; replies matched to requests by id; a CRC error raises `LinkError`.
- [ ] **Step 2: Run it.** Expected: fail.
- [ ] **Step 3: Implement `link.py` and `monitor.c`.** Keep the monitor's wire driver in one function table so JUMP can replace it.
- [ ] **Step 4: Run `make disc && make check`.** Expected: host tests pass, and in Nuance the monitor reaches "monitor: waiting" after RUN_END (Nuance has no port-2 device).
- [ ] **Step 5: Commit** "probe: resident monitor and host link protocol".

### Task 13: Capture, decode and compare tools; burn checklist; release

**Files:**
- Create: `host/nuonprobe/cli.py`, `host/tests/test_cli.py`, `lab.toml.example`, `docs/burning.md`, `README.md`

**Interfaces:**
- `python3 -m nuonprobe capture --seconds N --out results/<run_id>/` records S/PDIF with `arecord -D <spdif_device> -f S16_LE -c 2 -r <rate> -t raw` and video with ffmpeg from `<video_device>`. Devices come from `lab.toml`. `power_on` and `power_off` are shell commands from `lab.toml`, run with `--power-cycle`.
- `python3 -m nuonprobe decode results/<run_id>/` decodes both captures, cross-checks them, and writes `results.json`, `dumps/` and a summary.
- `python3 -m nuonprobe compare A B` lists tests whose values differ, with derived cycles side by side.
- `README.md`: what the project is, how to build, how to run in Nuance, how to capture. `docs/burning.md`: build, burn CD-RW/CD-R with ISO 9660 in track-at-once mode, cabling, start captures before power-on, what the status area means, and how to use the skip list.

- [ ] **Step 1: Write `test_cli.py`.** `decode` on a directory with a synthetic raw capture and synthetic video frames gives `results.json` with the channel marked `exact`. `compare` of two synthetic results lists exactly the changed test.
- [ ] **Step 2: Run it.** Expected: fail.
- [ ] **Step 3: Implement `cli.py`, then write `lab.toml.example`, `README.md` and `docs/burning.md`.**
- [ ] **Step 4: Run the full check.** `make disc && make check && make smoke`. Expected: everything passes. Nuance's full run produces `results/nuance-<date>/results.json` with every test present.
- [ ] **Step 5: Commit** "host: capture, decode and compare tools; burning guide", then tag `disc-v1` and push.
