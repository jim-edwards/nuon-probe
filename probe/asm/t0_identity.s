; T0: identity tests.
;
; Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
;
; Tests for MPEs 0-2 are copied to the start of instruction RAM and must be
; position independent. They write their values to the start of data RAM
; and halt.

	.text

	.align.v
	.export _t_constants, _t_constants_end
_t_constants:
	mv_s #$20100000,r1
	mv_s #$12345678,r0
	st_s r0,(r1)
	add #4,r1
	mv_s #$9ABCDEF0,r0
	st_s r0,(r1)
	halt
	nop
	nop
_t_constants_end:
