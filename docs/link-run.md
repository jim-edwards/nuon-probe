# Running the probe through the debugger

A player that runs nuon-llvm's debug monitor (`debugger/docs/debugger.md`
in [nuon-llvm](https://github.com/jim-edwards/nuon-llvm)) can load the
probe over the controller-port link adapter: no disc to burn, and no
capture.

## Build

```sh
make -C probe B=../build/link LINK=1 COF2ELF=/path/to/nuon-cof2elf
```

This builds `build/link/probe.elf` and `build/link/suite.json`. The link
build keeps every frame in a log in SDRAM instead of sending it out on
S/PDIF and video, skips the start menu, and has no monitor at the end:
`main` frees the MPEs and the memory it took and returns, and nuondbg
stops it there.

## Run

With the player at the debug monitor and nothing else using the link:

```sh
PYTHONPATH=host python3 -m nuonprobe link-run --out results/RUN \
    --tools /path/to/nuon-llvm/build/bin
```

`--tools` is where nuondbg finds `llvm-mc`. The command:

1. runs `nuondbg.py run build/link/probe.elf`, which loads the probe (about
   800 KB, a few minutes over the link), runs it until `main` returns, and
   saves `probe_link` (`probe/src/out_link.h`): where the log is and how
   long it is;
2. reads the log with `nuondbg.py read` into `results/RUN/link.bin`;
3. decodes it like a capture, into `results.json`, `dumps/` and
   `summary.txt`.

`nuondbg.log` keeps what nuondbg printed. `python3 -m nuonprobe decode
results/RUN` decodes `link.bin` again.

## What to leave out

The player has to stay up, because getting it back to the monitor means
booting a CD again. Leave out of the link suite anything known to wedge
the hardware: the Other Bus DMAs from the flash and SRAM 0, and the Main
Bus DMA through MPE 2's instruction ROM window, never finished on discs
1.2 and 1.3. They left MPE 1's DMA stuck until the player was switched
off.
