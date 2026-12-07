; Conventions for tests that run on MPEs 0-2, shared with probe/src/mpe.c.
;
; Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
;
; A test is copied to the start of instruction RAM, so it must be position
; independent. It writes its values from RESULTS on, then ends with
; test_done, which writes DONE_MAGIC to DONE_ADDR and halts.

RESULTS    = $20100000
DONE_ADDR  = $20100FFC
DONE_MAGIC = $444F4E45

	.macro test_done
	mv_s #DONE_MAGIC,r0
	mv_s #DONE_ADDR,r1
	st_s r0,(r1)
	halt
	nop
	nop
	.mend
