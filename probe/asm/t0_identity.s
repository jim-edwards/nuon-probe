; T0: identity tests.
;
; Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.

	.include "test.i"

	.text

	.align.v
	.export _t_constants, _t_constants_end
_t_constants:
	mv_s #RESULTS,r1
	mv_s #$12345678,r0
	st_s r0,(r1)
	add #4,r1
	mv_s #$9ABCDEF0,r0
	st_s r0,(r1)
	test_done
_t_constants_end:

; Never finishes: checks that the runner times a test out and carries on.
	.align.v
	.export _t_hang, _t_hang_end
_t_hang:
	bra _t_hang,nop
_t_hang_end:
