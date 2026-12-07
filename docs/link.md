# The monitor link

After the automatic suite finishes, the probe runs a resident monitor. A
host can then upload and run tests without burning another disc. Holding
the NUON button during the first two seconds after boot skips the suite and
goes straight to the monitor.

## Wiring

The link adapter goes on **controller port 1**. Port 2 is a slave in the
NUON's controller interface: it transfers only when port 1 does, so it
cannot carry the link alone. A normal controller can sit on port 2 for the
skip list. An adapter that also behaves as a standard controller during
boot can drive the skip list itself, so no other controller is needed.

## Wire protocol

The player is the bus master and clocks every transfer. The monitor sets
the bus clock's half-period to 270 system clocks (100 kHz), the low end of
the 100-200 kHz that NUON controllers are known to run at. SET_CLOCK
changes it; the clock the BIOS had set is logged when the monitor starts.

- **Host to player.** The monitor sends the command word `0x4E504F4C`
  ("NPOL"). The adapter answers with the next 32-bit word from the host, or
  with a null response when it has nothing queued. While linked, the
  monitor polls continuously. While waiting, it polls every 100 ms.
- **Player to host.** The monitor sends each reply word as port data. The
  adapter passes it to the host.

Requests and replies are frames in the probe's usual format (see
`host/nuonprobe/frames.py`): sync, header, length, payload, CRC-32. A
request's frame type is its command, and its payload starts with a request
id. Every reply is a MONITOR_REPLY frame, `[request id, words...]`. Each
reply also goes out over S/PDIF and on screen, so a link that only works
from host to player is still usable.

| Command | Value | Arguments | Reply |
|---------|-------|-----------|-------|
| PING | `0x40` | any words | the same words |
| READ | `0x41` | address, count (at most 1000) | the words (other MPEs' memory is read by DMA) |
| WRITE | `0x42` | address, words... | count written (cache written back) |
| RUN | `0x43` | MPE, entry, end, values, timeout (us), kind | status, elapsed (us), values |
| STOP | `0x44` | MPE | nothing |
| STATE | `0x45` | MPE | mpectl, excepsrc, intsrc, intctl, inten1 |
| SET_CLOCK | `0x46` | half-period in system clocks | nothing |
| JUMP | `0x47` | address | sent before the call; the routine may replace the wire driver and return |

RUN takes code that is already in system memory (put there with WRITE),
copies it into the MPE's instruction RAM, and runs it as the suite runs
its tests (`probe/asm/test.i`).

## Replacing the wire driver

The wire driver is a table of two functions, `monitor_wire` (see
`probe/src/monitor.h`). An uploaded routine run with JUMP can point them
at new code and return. The monitor then continues with the new driver, so
the burned disc only has to be good enough to get a first link working.

## Status

The adapter firmware is not written yet. Until it is, this protocol is the
monitor's side of the contract, and it has only been checked in the
emulator. There, the monitor starts and waits, because Nuance does not
emulate the controller interface.
