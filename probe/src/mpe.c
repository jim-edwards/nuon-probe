/*
 * Running tests on MPEs.
 *
 * A test for MPEs 0-2 is copied to the start of the MPE's instruction RAM
 * and started there. It writes its values from the start of data RAM and
 * marks completion with a magic word at the end of the first 4 KB (see
 * probe/asm/test.i). The BIOS cannot say whether another MPE is still
 * running, so the runner polls that word.
 *
 * Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
 */
#include <nuon/bios.h>
#include <nuon/mpe.h>
#include <nuon/mutil.h>
#include <nuon/cache.h>
#include <nuon/time.h>
#include "mpe.h"
#include "out_audio.h"

#define IRAM_BASE  0x20300000
#define DTRAM_BASE 0x20100000
#define DTRAM_SIZE 4096
#define DONE_ADDR  (DTRAM_BASE + DTRAM_SIZE - 4)
#define DONE_MAGIC 0x444F4E45
#define EXCEPSRC   0x20500010

static int owned[4];
static u32 zeros[DTRAM_SIZE / 4];

/* DMA lands in these, then their cache lines are invalidated. The CPU never
   writes them, so no dirty line can be lost or written back over the data.
   128 bytes is the largest cache line. */
static u32 done_buf[32] __attribute__((aligned(128)));
static u32 values_buf[DTRAM_SIZE / 4] __attribute__((aligned(128)));

void mpe_setup(void)
{
    int n;

    _MediaShutdownMPE();
    for (n = 0; n < 3; n++)
        owned[n] = _MPEAllocSpecific(n) == n;
}

static u32 read_done(int m)
{
    CopyFromMPE(m, done_buf, (void *)DONE_ADDR, 4);
    _DCacheInvalidateRegion(done_buf, done_buf + 32);
    return done_buf[0];
}

static u32 now_us(void)
{
    long secs = 0, usecs = 0;

    _TimeElapsed(&secs, &usecs);
    return (u32)secs * 1000000UL + (u32)usecs;
}

int mpe_run_test(const suite_entry *t, u32 *values, int max_values, u32 timeout_us,
                 u32 *elapsed_us)
{
    int m = t->mpe;
    int n = t->nvalues < (u32)max_values ? (int)t->nvalues : max_values;
    unsigned long start, limit_ms = timeout_us / 1000 + 1;

    u32 t0;

    *elapsed_us = 0;
    if (m == MPE_SELF) {
        /* A hang here stops everything, so get earlier results out first. */
        out_flush();
        t0 = now_us();
        ((void (*)(u32 *))t->entry)(values);
        *elapsed_us = now_us() - t0;
        return ST_OK;
    }
    if (m > 3 || !owned[m])
        return ST_SKIPPED;

    _MPEStop(m);
    _MPELoad(m, (void *)DTRAM_BASE, zeros, DTRAM_SIZE);
    _MPELoad(m, (void *)IRAM_BASE, (void *)t->entry, t->end - t->entry);
    _MPERun(m, (void *)IRAM_BASE);

    t0 = now_us();
    start = _TimeElapsed(0, 0);
    while (read_done(m) != DONE_MAGIC) {
        if (_TimeElapsed(0, 0) - start > limit_ms) {
            *elapsed_us = now_us() - t0;
            _MPEStop(m);
            return _MPEReadRegister(m, (void *)EXCEPSRC) ? ST_FAULT : ST_TIMEOUT;
        }
        out_pump();
    }
    *elapsed_us = now_us() - t0;
    _MPEStop(m);
    if (n > 0) {
        int i;

        CopyFromMPE(m, values_buf, (void *)DTRAM_BASE, n * 4);
        _DCacheInvalidateRegion(values_buf, values_buf + DTRAM_SIZE / 4);
        for (i = 0; i < n; i++)
            values[i] = values_buf[i];
    }
    return ST_OK;
}
