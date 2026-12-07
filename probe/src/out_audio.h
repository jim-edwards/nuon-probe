/*
 * Framed output over the audio DMA buffer (and from there S/PDIF).
 *
 * Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
 */
#ifndef PROBE_OUT_AUDIO_H
#define PROBE_OUT_AUDIO_H

#include "frame.h"

/* Returns 0 on success, or a negative error. */
int out_init(void);

/* The sample rate chosen by out_init, in Hz. */
long out_rate(void);

/* Queue one frame. Blocks (pumping) while the queue is full. */
void out_frame(int type, const u32 *payload, int n);

/* Refill played halves of the DMA buffer. Call often. */
void out_pump(void);

/* A LOG frame: ASCII, packed big-endian. */
void out_log(const char *text);

/* Also show dump chunks on screen (slow). */
void out_set_video_dumps(int on);

/* Wait until everything queued has gone out on both channels. */
void out_flush(void);

#endif
