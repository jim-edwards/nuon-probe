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

/* kind indices, as in host/nuonprobe/suite.py */
#define KIND_DUMP 3
#define KIND_QUIET 4

/* The id of the test being run, for tests that send their own frames. */
extern u32 current_test_id;

/* RESULT status codes */
#define ST_OK      0
#define ST_FAULT   1
#define ST_SKIPPED 2
#define ST_TIMEOUT 3

/* Free MPEs 0-2 for tests (shuts the media MPE down). */
void mpe_setup(void);

/* MPEs 0-2's mpectl as mpe_setup found them: before it shut the media MPE
   down, after, and after it took them. */
#define MPECTL_STEPS 3
extern u32 mpe_setup_mpectl[MPECTL_STEPS][3];

/* MPE 1's mpectl through running one test on it; returns how many values
   (MPECTL_RUN_STEPS), or 0 if MPE 1 is not the probe's. */
#define MPECTL_RUN_STEPS 10
int mpe_mpectl_steps(u32 *values);

/* Give the MPEs and memory mpe_setup took back (the link build). */
void mpe_finish(void);

/* The address of the dump buffer mpe_setup found room for, and its size in
   bytes; 0 and 0 if none. */
u32 mpe_dump_buffer(u32 *size);

/* Run one test. Fills values (at most max_values) when it returns ST_OK,
   and the time it took in microseconds, as the BIOS clock tells it. */
int mpe_run_test(const suite_entry *t, u32 *values, int max_values, u32 timeout_us,
                 u32 *elapsed_us);

/* After ST_FAULT or ST_TIMEOUT: the stopped MPE's excepsrc, pcexec and
   pcfetch, in that order. */
#define FAULT_VALUES 3
void mpe_fault_values(u32 *values);

/* Send bytes of data as DUMP_CHUNK frames for test id; returns their CRC. */
u32 mpe_emit_dump(u32 id, const u32 *data, u32 bytes);

#endif
