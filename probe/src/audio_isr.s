; Audio interrupt: acknowledge it and count it. The refill happens in
; out_pump(), outside the interrupt, because the BIOS is not re-entrant.
;
; Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
;
; Called by the BIOS level 1 handler with jsr; may use v0-v2, r29, rc0, rc1.

	.text
	.alignlog 1
	.import _audio_irq_count
	.export _audio_isr
_audio_isr:
	st_s #$08000000,intclr
	mv_s #_audio_irq_count,r1
	ld_s (r1),r0
	nop
	add #1,r0
	rts
	st_s r0,(r1)
	nop
