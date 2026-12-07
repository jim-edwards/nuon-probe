; Communication Bus targets and registers used for timing.
;
; Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
;
; Timers and video counters are outside the MPE: they are read by sending a
; Communication Bus packet {register, 0, 0, 0} and waiting for the reply
; {status, data, -, -}. llama macros cannot make unique labels, so the read
; sequences are emitted by host/nuonprobe/gen_timing.py.

COMM_VDG    = 65         ; video display generator
COMM_MISCIO = 69         ; timers, controller ports, other IO

VID_HCNT    = $0084      ; 54 MHz cycles within the line
VID_VCNT    = $008C      ; line within the field

IO_TIMERPRE = $0000      ; prescale counter
IO_TIMER0   = $0001
IO_TIMER1   = $0002
IO_TIMER2   = $0003

COMM_RX_FULL  = 31       ; commctl bits
COMM_TX_FULL  = 15
COMM_TX_FAIL  = 14
