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
#define MPECTL     0x20500000
#define EXCEPSRC   0x20500010
#define EXCEPCLR   0x20500020
#define PCFETCH    0x20500050
#define PCEXEC     0x20500070
#define COMMRECV3  0x2050081C /* reading it clears the receive buffer */
#define INTCLR     0x205000E0
#define INTCTL     0x205000F0
#define INTEN1     0x20500100

/* Give a partner this long to reach its loop before the test starts. */
#define PARTNER_START_US 2000

/* Dump tests copy into a buffer described to them by a parameter block in
   their data RAM: {buffer, size}. A test copies no more than the buffer
   holds, over the Other Bus into system RAM or the Main Bus into SDRAM.
   The N501's BIOS gave no system RAM at any size, so the runner halves the
   request until it fits, in system RAM and then in SDRAM. */
#define DUMP_PARAMS  0x20100F00
#define DUMP_BUF_MAX 0x200000
#define DUMP_BUF_MIN 0x10000
#define CHUNK_WORDS  (FRAME_MAX_PAYLOAD - 2)

static int owned[4];
static u32 zeros[DTRAM_SIZE / 4];
static u32 *dump_buf;
static u32 dump_buf_size;
/* Pixel DMA goes between MPE memory and SDRAM only, and the dump buffer may
   be in system RAM (Nuance's always is): these tests get 128 KB of SDRAM of
   their own, as the third word of the parameters. It is on a 64 KB boundary
   if there is room, so that the base does not overlap any address bits a
   map uses, and on a 512-byte one (the manual's for pixel maps) if not. */
#define PIX_BUF_BYTES 0x20000
static u32 *pix_buf;
static u32 fault_values[FAULT_VALUES];
static u32 dump_params[4] __attribute__((aligned(128)));
u32 current_test_id;

static void quiet(int m);

/* The runner reads a test MPE's data RAM with CopyFromMPE, a remote DMA.
   Remote DMA on the Other Bus into an MPE that is using its own Other Bus
   interface makes the Other Bus unusable, and many tests use it; so these
   buffers are in SDRAM, which puts the copies on the Main Bus. The CPU never
   writes them, so invalidating their cache lines loses nothing.
   128 bytes is the largest cache line. */
static u32 *done_buf;
static u32 *values_buf;

/* Poll a running test this often, so the polling barely disturbs it. */
#define POLL_INTERVAL_US 1000

/* A quiet test runs with the runner in a loop of registers first, for
   about this many turns (a few ms at least), so that only its interrupts
   use the buses. */
#define QUIET_TURNS 1000000UL

static u32 *alloc_dump_buf(int pool)
{
    u32 *buf;

    for (dump_buf_size = DUMP_BUF_MAX; dump_buf_size >= DUMP_BUF_MIN; dump_buf_size /= 2) {
        buf = _MemAlloc(dump_buf_size, 256, pool);
        if (buf)
            return buf;
    }
    dump_buf_size = 0;
    return 0;
}

u32 mpe_setup_mpectl[MPECTL_STEPS][3];

/* Not MPE 3's: run 44 hung the player with that, the probe asking the BIOS
   for its own MPE's register. */
static void note_mpectl(int step)
{
    int n;

    for (n = 0; n < 3; n++)
        mpe_setup_mpectl[step][n] = _MPEReadRegister(n, (void *)MPECTL);
}

void mpe_setup(void)
{
    int n;

    note_mpectl(0);
    _MediaShutdownMPE();
    note_mpectl(1);
    for (n = 0; n < 3; n++)
        owned[n] = _MPEAllocSpecific(n) == n;
    note_mpectl(2);

    done_buf = _MemAlloc(128, 128, kMemSDRAM);
    values_buf = _MemAlloc(DTRAM_SIZE + 128, 128, kMemSDRAM);
    dump_buf = alloc_dump_buf(kMemSysRam);
    if (!dump_buf)
        dump_buf = alloc_dump_buf(kMemSDRAM);
    pix_buf = _MemAlloc(PIX_BUF_BYTES, 0x10000, kMemSDRAM);
    if (!pix_buf)
        pix_buf = _MemAlloc(PIX_BUF_BYTES, 512, kMemSDRAM);
    dump_params[0] = (u32)dump_buf;
    dump_params[1] = dump_buf_size;
    dump_params[2] = (u32)pix_buf;
    /* MPELoad copies these by DMA, so they must be in memory, not the cache */
    _DCacheSyncRegion(dump_params, dump_params + 4);
    if (dump_buf)
        _DCacheSyncRegion(dump_buf, dump_buf + dump_buf_size / 4);
}

void mpe_finish(void)
{
    int n;

    for (n = 0; n < 3; n++)
        if (owned[n]) {
            quiet(n);
            _MPEFree(n);
            owned[n] = 0;
        }
    if (dump_buf)
        _MemFree(dump_buf);
    if (values_buf)
        _MemFree(values_buf);
    if (done_buf)
        _MemFree(done_buf);
    if (pix_buf)
        _MemFree(pix_buf);
    dump_buf = values_buf = done_buf = pix_buf = 0;
    dump_buf_size = 0;
}

u32 mpe_dump_buffer(u32 *size)
{
    *size = dump_buf_size;
    return (u32)dump_buf;
}

void mpe_fault_values(u32 *values)
{
    int i;

    for (i = 0; i < FAULT_VALUES; i++)
        values[i] = fault_values[i];
}

u32 mpe_emit_dump(u32 id, const u32 *data, u32 bytes)
{
    static u32 frame[2 + CHUNK_WORDS];
    u32 off, i, n, words = bytes / 4;

    for (off = 0; off < words; off += CHUNK_WORDS) {
        n = words - off < CHUNK_WORDS ? words - off : CHUNK_WORDS;
        frame[0] = id;
        frame[1] = off * 4;
        for (i = 0; i < n; i++)
            frame[2 + i] = data[off + i];
        out_frame(FT_DUMP_CHUNK, frame, 2 + n);
    }
    return frame_crc32(0, data, words);
}

/* Stop an MPE and leave it clean, whatever the last test did: interrupts
   off, no exception pending (a test's final halt sets one), no packet
   waiting in its receive buffer. */
static void quiet(int m)
{
    _MPEStop(m);
    _MPEWriteRegister(m, (void *)INTEN1, 0);
    _MPEWriteRegister(m, (void *)INTCLR, 0xFFFFFFFF);
    _MPEWriteRegister(m, (void *)INTCTL, 0x88); /* set both software masks, */
    _MPEWriteRegister(m, (void *)INTCTL, 0x11); /* then clear the hardware ones */
    _MPEWriteRegister(m, (void *)EXCEPCLR, 0x1FFF);
    _MPEReadRegister(m, (void *)COMMRECV3);
}

static void start(int m, u32 entry, u32 end)
{
    quiet(m);
    _MPELoad(m, (void *)DTRAM_BASE, zeros, DTRAM_SIZE);
    _MPELoad(m, (void *)DUMP_PARAMS, dump_params, sizeof dump_params);
    _MPELoad(m, (void *)IRAM_BASE, (void *)entry, end - entry);
    _MPERun(m, (void *)IRAM_BASE);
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

static int run_on_mpe(const suite_entry *t, u32 *values, int max_values, u32 timeout_us,
                      u32 *elapsed_us);

/* After a dump test, however it ended: send what it copied. */
static void finish_dump(const suite_entry *t, u32 *values)
{
    u32 bytes;

    CopyFromMPE(t->mpe, values_buf, (void *)DTRAM_BASE, 4);
    _DCacheInvalidateRegion(values_buf, values_buf + 32);
    bytes = values_buf[0] & ~3UL;
    if (!dump_buf || bytes > dump_buf_size)
        bytes = 0;
    if (bytes)
        _DCacheInvalidateRegion(dump_buf, dump_buf + bytes / 4);
    values[0] = bytes;
    values[1] = mpe_emit_dump(t->id, dump_buf, bytes);
}

int mpe_run_test(const suite_entry *t, u32 *values, int max_values, u32 timeout_us,
                 u32 *elapsed_us)
{
    int p = t->partner_mpe, status;
    u32 t0;

    current_test_id = t->id;
    *elapsed_us = 0;
    if (t->mpe != MPE_SELF && (!done_buf || !values_buf))
        return ST_SKIPPED;
    if (t->kind == KIND_DUMP && t->mpe != MPE_SELF) {
        if (!dump_buf)
            return ST_SKIPPED;
        status = run_on_mpe(t, values, max_values, timeout_us, elapsed_us);
        if (status != ST_SKIPPED)
            finish_dump(t, values);
        return status;
    }
    if (p == MPE_SELF)
        return run_on_mpe(t, values, max_values, timeout_us, elapsed_us);
    *elapsed_us = 0;
    if (p > 2 || !owned[p])
        return ST_SKIPPED;
    start(p, t->partner_entry, t->partner_end);
    t0 = now_us();
    while (now_us() - t0 < PARTNER_START_US)
        out_pump();
    status = run_on_mpe(t, values, max_values, timeout_us, elapsed_us);
    quiet(p);
    return status;
}

static int run_on_mpe(const suite_entry *t, u32 *values, int max_values, u32 timeout_us,
                      u32 *elapsed_us)
{
    int m = t->mpe;
    int n = t->nvalues < (u32)max_values ? (int)t->nvalues : max_values;
    unsigned long started, limit_ms = timeout_us / 1000 + 1;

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

    start(m, t->entry, t->end);
    if (t->kind == KIND_QUIET) {
        unsigned long turns;

        for (turns = QUIET_TURNS; turns; turns--)
            __asm__ volatile ("");
    }

    t0 = now_us();
    started = _TimeElapsed(0, 0);
    while (read_done(m) != DONE_MAGIC) {
        u32 waited = now_us();

        while (now_us() - waited < POLL_INTERVAL_US)
            out_pump();
        if (_TimeElapsed(0, 0) - started > limit_ms) {
            int status;

            *elapsed_us = now_us() - t0;
            _MPEStop(m);
            fault_values[0] = _MPEReadRegister(m, (void *)EXCEPSRC);
            fault_values[1] = _MPEReadRegister(m, (void *)PCEXEC);
            fault_values[2] = _MPEReadRegister(m, (void *)PCFETCH);
            status = fault_values[0] ? ST_FAULT : ST_TIMEOUT;
            quiet(m);
            return status;
        }
        out_pump();
    }
    *elapsed_us = now_us() - t0;
    quiet(m);
    if (n > 0) {
        int i;

        CopyFromMPE(m, values_buf, (void *)DTRAM_BASE, n * 4);
        _DCacheInvalidateRegion(values_buf, values_buf + DTRAM_SIZE / 4);
        for (i = 0; i < n; i++)
            values[i] = values_buf[i];
    }
    return ST_OK;
}

/* MPE 1's mpectl after each step the runner takes to run a test on it,
   starting with it as the last test left it; the constants test is run. */
extern char t_constants[], t_constants_end[];

int mpe_mpectl_steps(u32 *values)
{
    int k = 0, m = 1;
    u32 t0;

#define NOTE() (values[k++] = _MPEReadRegister(m, (void *)MPECTL))
    if (!owned[m])
        return 0;
    NOTE();
    _MPEStop(m);
    NOTE();
    _MPEWriteRegister(m, (void *)MPECTL, 0x440);
    NOTE();
    _MPEWriteRegister(m, (void *)INTEN1, 0);
    _MPEWriteRegister(m, (void *)INTCLR, 0xFFFFFFFF);
    _MPEWriteRegister(m, (void *)INTCTL, 0x88);
    _MPEWriteRegister(m, (void *)INTCTL, 0x11);
    _MPEWriteRegister(m, (void *)EXCEPCLR, 0x1FFF);
    _MPEReadRegister(m, (void *)COMMRECV3);
    NOTE();
    _MPELoad(m, (void *)DTRAM_BASE, zeros, DTRAM_SIZE);
    NOTE();
    _MPELoad(m, (void *)DUMP_PARAMS, dump_params, sizeof dump_params);
    NOTE();
    _MPELoad(m, (void *)IRAM_BASE, t_constants, t_constants_end - t_constants);
    NOTE();
    _MPERun(m, (void *)IRAM_BASE);
    NOTE();
    t0 = now_us();
    while (read_done(m) != DONE_MAGIC && now_us() - t0 < 100000)
        ;
    NOTE();
    quiet(m);
    NOTE();
#undef NOTE
    return k;
}
