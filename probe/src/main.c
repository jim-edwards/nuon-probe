/*
 * NUON probe disc: boot sequence and suite loop.
 *
 * Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
 */

#include <nuon/bios.h>
#include <nuon/joystick.h>
#include <nuon/msprintf.h>
#include <nuon/time.h>
#include <nuon/video.h>
#include "version.h"
#include "frame.h"
#include "monitor.h"
#include "mpe.h"
#include "out_audio.h"
#ifdef PROBE_LINK
#include "out_link.h"
#endif
#include "screen.h"
#include "tests_self.h"

#define MAX_TESTS  4096
#define MAX_VALUES 1000

extern u32 suite_count;
extern u32 suite_hash;
extern suite_entry suite_table[];

static unsigned char skip[MAX_TESTS];
static u32 result[3 + MAX_VALUES];

static u32 boot_nonce(void)
{
    long secs = 0, usecs = 0;

    _TimeElapsed(&secs, &usecs);
    return (u32)secs * 1000000UL + (u32)usecs;
}

static void send_run_header(void)
{
    static u32 pattern[CHANNEL_PATTERN_WORDS];
    u32 header[4];
    int i;

#ifndef PROBE_LINK
    frame_channel_pattern(pattern);
    for (i = 0; i < 3; i++)
        out_frame(FT_CHANNEL_TEST, pattern, CHANNEL_PATTERN_WORDS);
#else
    (void)pattern;
    (void)i;
#endif
    header[0] = PROBE_VERSION;
    header[1] = boot_nonce();
    header[2] = suite_hash;
    header[3] = out_rate();
    out_frame(FT_RUN_HEADER, header, 4);
}

/* Any controller: port 1 is _Controller[1-4], port 2 is [5-8]. */
static unsigned buttons(void)
{
    unsigned b = 0;
    int i;

    if (_Controller)
        for (i = 1; i <= 8; i++)
            b |= _Controller[i].buttons;
    return b;
}

/* Wait one video field, keeping the output going. */
static void next_field(void)
{
    long field = _VidSync(-1);

    while (_VidSync(-1) == field)
        out_pump();
}

static void show_skip_entry(int i)
{
    char line[SPRINTF_MAX];

    msprintf(line, "test %d/%ld id %08lx  %s", i + 1, (long)suite_count,
             (long)suite_table[i].id, skip[i] ? "skip" : "run");
    screen_status(line, 3);
}

/* In the first two seconds, START opens the skip list and the NUON button goes
   straight to the monitor. Returns 1 for the monitor. */
static int skip_menu(void)
{
    unsigned prev, now;
    int i, cursor = 0;

    for (i = 0; i < 120 && !(buttons() & (JOY_START | CTRLR_BUTTON_NUON)); i++)
        next_field();
    if (buttons() & CTRLR_BUTTON_NUON)
        return 1;
    if (!(buttons() & JOY_START) || suite_count == 0)
        return 0;

    screen_status("skip: up/down 1, left/right 50, a this one, b this and after, start", 2);
    while (buttons() & JOY_START)
        next_field();
    show_skip_entry(cursor);
    prev = buttons();
    for (;;) {
        next_field();
        now = buttons();
        if ((now & ~prev) & JOY_START)
            break;
        if ((now & ~prev) & JOY_UP)
            cursor = cursor > 0 ? cursor - 1 : (int)suite_count - 1;
        if ((now & ~prev) & JOY_DOWN)
            cursor = cursor < (int)suite_count - 1 ? cursor + 1 : 0;
        if ((now & ~prev) & JOY_LEFT)
            cursor = cursor >= 50 ? cursor - 50 : 0;
        if ((now & ~prev) & JOY_RIGHT)
            cursor = cursor + 50 < (int)suite_count ? cursor + 50 : (int)suite_count - 1;
        if ((now & ~prev) & JOY_A)
            skip[cursor] = !skip[cursor];
        if ((now & ~prev) & JOY_B) {
            int j, on = !skip[cursor];

            for (j = cursor; j < (int)suite_count && j < MAX_TESTS; j++)
                skip[j] = on;
        }
        if (now != prev)
            show_skip_entry(cursor);
        prev = now;
    }
    screen_status("", 3);
    return 0;
}

static void run_suite(void)
{
    char line[SPRINTF_MAX];
    u32 i, sent = 0, skipped = 0, end[2];
    u32 count = suite_count < MAX_TESTS ? suite_count : MAX_TESTS;

    for (i = 0; i < count; i++) {
        const suite_entry *t = &suite_table[i];
        int status, n = 0;
        u32 elapsed = 0;

        msprintf(line, "test %ld/%ld id %08lx", (long)i + 1, (long)count, (long)t->id);
        screen_status(line, 2);
        if (skip[i]) {
            status = ST_SKIPPED;
        } else {
            /* the riskier groups could hang the player: get earlier results out */
            if (t->kind == KIND_DUMP || (t->id >> 24) >= 5)
                out_flush();
            status = mpe_run_test(t, result + 3, MAX_VALUES, t->timeout_us, &elapsed);
            /* a dump reports how far it got even when it failed; any test
               that failed reports where its MPE stopped, a dump after its
               values */
            if (status == ST_OK || (t->kind == KIND_DUMP && status != ST_SKIPPED)) {
                n = t->nvalues < MAX_VALUES ? t->nvalues : MAX_VALUES;
                if ((status == ST_FAULT || status == ST_TIMEOUT) &&
                    n + FAULT_VALUES <= MAX_VALUES) {
                    mpe_fault_values(result + 3 + n);
                    n += FAULT_VALUES;
                }
            } else if (status == ST_FAULT || status == ST_TIMEOUT) {
                mpe_fault_values(result + 3);
                n = FAULT_VALUES;
            }
        }
        if (status == ST_SKIPPED)
            skipped++;
        result[0] = t->id;
        result[1] = status;
        result[2] = elapsed;
        out_frame(FT_RESULT, result, 3 + n);
        sent++;
    }
    end[0] = sent;
    end[1] = skipped;
    out_frame(FT_RUN_END, end, 2);
    msprintf(line, "done: %ld results, %ld skipped", (long)sent, (long)skipped);
    screen_status(line, 2);
}

int main(void)
{
    char line[SPRINTF_MAX];
    int monitor_first;

    capture_boot_state();
    screen_init();
    msprintf(line, "nuon probe %ld.%ld", (long)(PROBE_VERSION >> 16),
             (long)(PROBE_VERSION & 0xFFFF));
    screen_status(line, 0);

    if (out_init() < 0) {
        screen_status("output: out of memory", 1);
        for (;;)
            ;
    }
    msprintf(line, "audio %ld hz, suite %08lx", out_rate(), (long)suite_hash);
    screen_status(line, 1);
    send_run_header();

#ifdef PROBE_LINK
    /* Loaded by a debugger: no menu, and no monitor afterwards. */
    monitor_first = 0;
#else
    monitor_first = skip_menu();
#endif
    mpe_setup();
    {
        u32 size, at = mpe_dump_buffer(&size);

        msprintf(line, "dump buffer %ld KB at %08lx", (long)(size / 1024), (long)at);
        out_log(line);
        size = screen_dma_flags(&at);
        msprintf(line, "picture dma flags %08lx at %08lx, filter %ld", (long)size, (long)at,
                 (long)screen_filter());
        out_log(line);
        {
            int status = screen_overlay(&size, &at);

            if (status != -1) {
                msprintf(line, "overlay dma flags %08lx at %08lx, _VidConfig %d", (long)size, (long)at, (long)status);
                out_log(line);
            }
        }
    }
#if !defined(PROBE_NUANCE) && !defined(PROBE_LINK)
    /* The N501's S/PDIF did not arrive bit-exact, so the dumps go on the
       screen as well. The emulator build would take too long to show them. */
    out_set_video_dumps(1);
#endif
    if (!monitor_first)
        run_suite();
#ifdef PROBE_LINK
    /* The debugger loads the next program into this one's place: leave
       nothing allocated behind. */
    mpe_finish();
    screen_fini();
    out_link_finish();
#else
    monitor_run();
#endif
    return 0;
}
