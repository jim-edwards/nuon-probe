/*
 * NUON probe disc: boot sequence.
 *
 * Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
 */

#include <nuon/bios.h>
#include <nuon/msprintf.h>
#include <nuon/time.h>
#include "version.h"
#include "frame.h"
#include "out_audio.h"
#include "screen.h"

#define SUITE_HASH 0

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

    frame_channel_pattern(pattern);
    for (i = 0; i < 3; i++)
        out_frame(FT_CHANNEL_TEST, pattern, CHANNEL_PATTERN_WORDS);
    header[0] = PROBE_VERSION;
    header[1] = boot_nonce();
    header[2] = SUITE_HASH;
    header[3] = out_rate();
    out_frame(FT_RUN_HEADER, header, 4);
}

int main(void)
{
    char line[SPRINTF_MAX];

    screen_init();
    msprintf(line, "nuon probe %ld.%ld", (long)(PROBE_VERSION >> 16),
             (long)(PROBE_VERSION & 0xFFFF));
    screen_status(line, 0);

    if (out_init() < 0) {
        screen_status("audio: out of memory", 1);
    } else {
        msprintf(line, "audio %ld hz", out_rate());
        screen_status(line, 1);
        send_run_header();
    }

    for (;;)
        out_pump();
    return 0;
}
