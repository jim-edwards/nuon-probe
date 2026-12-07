/*
 * Running tests on MPEs.
 *
 * Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
 */
#ifndef PROBE_MPE_H
#define PROBE_MPE_H

#include "frame.h"

/* One entry of the generated _suite_table. */
typedef struct {
    u32 id;
    u32 entry;
    u32 end;        /* 0 for tests that run on the main MPE */
    u32 mpe;        /* 0-3, or MPE_SELF */
    u32 nvalues;
    u32 kind;
    u32 timeout_us;
    u32 partner_mpe;   /* MPE_SELF when there is none */
    u32 partner_entry; /* started before the test, stopped after it */
    u32 partner_end;
} suite_entry;

#define MPE_SELF 0xFF

/* RESULT status codes */
#define ST_OK      0
#define ST_FAULT   1
#define ST_SKIPPED 2
#define ST_TIMEOUT 3

/* Free MPEs 0-2 for tests (shuts the media MPE down). */
void mpe_setup(void);

/* Run one test. Fills values (at most max_values) when it returns ST_OK,
   and the time it took in microseconds, as the BIOS clock tells it. */
int mpe_run_test(const suite_entry *t, u32 *values, int max_values, u32 timeout_us,
                 u32 *elapsed_us);

#endif
