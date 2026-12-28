# nuon-probe

A test disc that measures how the NUON chip (Aries 2, in a Samsung
DVD-N501) actually behaves, plus host tools to capture and decode what it
reports. The measurements feed a cycle-accurate NUON core in MAME. See
[the proposal](docs/design/2026-12-06-mame-nuon-proposal.md).

## What the disc does

It runs about 500 tests across all of the chip's processors:

- **T0** identification registers and the state the BIOS leaves behind.
- **T1** which clocks can be read, and their rates.
- **T2** the cost of every instruction and packet form.
- **T3** result latencies, and whether stale values are visible.
- **T4** cache and bus access.
- **T5** DMA.
- **T6** the Communication Bus between processors.
- **T7** interrupts.
- **T8** the results and flags of ALU and multiply operations.
- **T9** dumps of on-chip ROMs, tag RAM, control registers, the flash and
  BIOS memory.

Results stream out as checksummed frames over S/PDIF, with a copy as cell
pages on component video. The player build also puts the dumps on the
screen, since S/PDIF has not yet arrived bit-exact. When the suite finishes, a resident monitor
waits for a link adapter on controller port 1, so later tests can be
uploaded instead of burned ([docs/link.md](docs/link.md)).

## Using it

[docs/burning.md](docs/burning.md) covers building, burning, capturing and
decoding a run. In short:

```sh
make disc && make check
PYTHONPATH=host python3 -m nuonprobe capture --out results/RUN --seconds 1200
PYTHONPATH=host python3 -m nuonprobe decode results/RUN
```

## Results

Each hardware run has a report in [docs/results](docs/results), with the
decoded results beside it. The findings that matter for an emulator are
collected on the MAME fork's wiki:
[Hardware Tests](https://github.com/jim-edwards/mame/wiki/Hardware-Tests).

## Layout

| Path | What it holds |
|------|---------------|
| `probe/src` | the disc's C framework: boot, output, runner, monitor |
| `probe/asm` | test conventions and hand-written tests |
| `suite/` | test definitions (`*.toml`) and the timing form lists (`forms/`) |
| `host/nuonprobe` | generators, decoders, results, the command line |
| `host/tests` | the tests (`make check`) |
| `tools/n501-firmware` | unpacks the N501's firmware (update disc or flash image) into files |
| `docs/` | the proposal, plans, and how-tos |

## License

BSD-3-Clause. See [LICENSE](LICENSE).
