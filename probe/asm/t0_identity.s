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

; The MPE's own configuration and interrupt registers.
	.align.v
	.export _t_config, _t_config_end
_t_config:
	mv_s #RESULTS,r2
	mv_s #$20500FF0,r1	; configa
	ld_s (r1),r0
	nop
	st_s r0,(r2)
	add #4,r2
	mv_s #$20500FF4,r1	; configb
	ld_s (r1),r0
	nop
	st_s r0,(r2)
	add #4,r2
	mv_s #$20500000,r1	; mpectl
	ld_s (r1),r0
	nop
	st_s r0,(r2)
	add #4,r2
	mv_s #$20500010,r1	; excepsrc
	ld_s (r1),r0
	nop
	st_s r0,(r2)
	add #4,r2
	mv_s #$205000D0,r1	; intsrc
	ld_s (r1),r0
	nop
	st_s r0,(r2)
	add #4,r2
	mv_s #$20500100,r1	; inten1
	ld_s (r1),r0
	nop
	st_s r0,(r2)
	add #4,r2
	mv_s #$205000F0,r1	; intctl
	ld_s (r1),r0
	nop
	st_s r0,(r2)
	add #4,r2
	mv_s #$20500FF8,r1	; dcachectl
	ld_s (r1),r0
	nop
	st_s r0,(r2)
	add #4,r2
	mv_s #$20500FFC,r1	; icachectl
	ld_s (r1),r0
	nop
	st_s r0,(r2)
	test_done
_t_config_end:
