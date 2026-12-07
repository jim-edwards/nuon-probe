/*
 * The resident monitor: requests over controller port 1, replies over the
 * same wire and over audio. Protocol: docs/link.md and host/nuonprobe/link.py.
 *
 * Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
 */
#ifndef PROBE_MONITOR_H
#define PROBE_MONITOR_H

#include "frame.h"

/* The wire driver. An uploaded routine run with JUMP may replace these and
   return; the monitor then carries on with the new driver. */
typedef struct {
    int (*poll)(u32 *word); /* 1 and a word from the host, or 0 */
    int (*send)(u32 word);  /* 1 when the word went out */
} wire_ops;

extern wire_ops monitor_wire;

/* Serve requests forever. */
void monitor_run(void);

#endif
