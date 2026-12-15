/*
 * The link build's output: frames kept in memory for the host to read.
 *
 * Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
 */
#ifndef PROBE_OUT_LINK_H
#define PROBE_OUT_LINK_H

#include "frame.h"

#define PROBE_LINK_MAGIC   0x4E504C4B /* "NPLK" */
#define PROBE_LINK_RUNNING 1
#define PROBE_LINK_DONE    2

/* Where the host finds the frames; shared with host/nuonprobe/linkrun.py. */
typedef struct {
    u32 magic;
    u32 state;
    u32 log;      /* address of the first frame word */
    u32 words;    /* words written */
    u32 capacity; /* words the log holds */
    u32 lost;     /* words that did not fit */
} probe_link_info;

extern probe_link_info probe_link;

/* The run is over: mark it done and give the memory back. */
void out_link_finish(void);

#endif
