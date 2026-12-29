# Runs 37-39: when vidCtrl takes effect, and DMA against another MPE's misses (N501, 28 December 2026)

Through the debug monitor's link, with the probe's 32-bit picture on.

## vidCtrl (runs 37 and 39)

`vidctl_*` wait for a line (100 in the first field, 363 in the second),
turn the main channel off through vidCtrl, then time 32 Main Bus reads of
64 longs, each 8 lines after the last and 1000 ticks into the window, as
`dmaplace`'s are; then turn it back on and time 32 more. A read the
display holds up (100 to 157 ticks) shows the channel fetching; one it
does not takes 80. `vidctlrb_*` (run 39) keep vidCtrl as it reads back
after each read in place of the pixel counter.

- The first read after turning the channel off, 8 lines later, is not
  held up, nor are any after it in that field; the first after turning
  it on is held up.
- In the next field the reads are held up again, and vidCtrl reads back
  `182` again from the vertical blanking on (between lines 268 and 276 in
  one test, 6 and 14 in the other): the BIOS writes its own value back.

So a vidCtrl write takes effect at once (within 8 lines), and what looked
like the player turning the display back on at the next field is the BIOS.

## DMA against another MPE's cache misses (run 38)

`*_vsmiss` run the `otherplace` and `dmaplace` tests as `quiet` tests
with MPE 0 as a partner making cache misses without a break, a 32-byte
line at a time through 64 KB: of System Bus SDRAM for the Other Bus tests,
of Main Bus SDRAM for the Main Bus ones. Medians and means, against the
same transfers as `quiet` tests with no partner (run 31):

| transfer | alone | against misses |
| --- | --- | --- |
| Other Bus read, 4 longs | 30 / 31.6 | 31 / 39.0 |
| Other Bus read, 32 longs | 79 / 89.5 | 169 / 218.2 |
| Other Bus read, 128 longs | 247 / 259.7 | 400 / 464.6 |
| Other Bus write, 4 longs | 23 / 34.7 | 54 / 121.1 |
| Other Bus write, 32 longs | 75 / 88.8 | 72 / 81.0 |
| Other Bus write, 128 longs | 240 / 253.9 | 242 / 249.2 |
| Main Bus read, 4 longs | 35 / 37.3 | 40 / 45.0 |
| Main Bus read, 64 longs | 108 / 110.7 | 126 / 119.5 |
| Main Bus write, 4 longs | 18 / 18.3 | 18 / 21.0 |
| Main Bus write, 64 longs | 87 / 88.2 | 101 / 110.8 |

Reads from System Bus SDRAM share it with the misses and take up to twice
as long; Other Bus writes into another MPE's data RAM, which do not touch
SDRAM, are not held up, except short ones, which now and then wait more
than 200 ticks for a reason not known. Main Bus transfers are held up a
little, as the misses there take less of the SDRAM's time.
