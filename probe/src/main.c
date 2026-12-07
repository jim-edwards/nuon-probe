/*
 * NUON probe disc: boot sequence.
 *
 * Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
 */

#include <nuon/dma.h>
#include <nuon/mutil.h>
#include <nuon/bios.h>
#include <nuon/mml2d.h>
#include <nuon/time.h>
#include "version.h"
#include "frame.h"
#include "out_audio.h"

#define SCREEN_W 720
#define SCREEN_H 480

/* YCrCb colours */
#define COL_BLACK 0x10808000
#define COL_WHITE 0xEB808000
#define COL_GREY  0x60808000

#define SUITE_HASH 0

static mmlSysResources sys_res;
static mmlGC gc;
static mmlDisplayPixmap screen;

static void fill_block(int x, int y, long colour)
{
    _DMABiLinear(screen.dmaFlags | DMA_DIRECT_BIT, screen.memP,
                 (8 << 16) | x, (8 << 16) | y, (void *)colour);
}

/* A grey screen with a white frame, so a capture shows the whole picture. */
static void test_card(void)
{
    int x, y;

    for (y = 0; y < SCREEN_H; y += 8)
        for (x = 0; x < SCREEN_W; x += 8) {
            int edge = x < 16 || y < 16 || x >= SCREEN_W - 16 || y >= SCREEN_H - 16;
            fill_block(x, y, edge ? COL_WHITE : COL_GREY);
        }
}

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
    mmlPowerUpGraphics(&sys_res);
    mmlInitGC(&gc, &sys_res);
    mmlInitDisplayPixmaps(&screen, &sys_res, SCREEN_W, SCREEN_H, e888Alpha, 1, 0);
    test_card();
    mmlSimpleVideoSetup(&screen, &sys_res, eTwoTapVideoFilter);
    DebugWS(screen.dmaFlags, screen.memP, 32, 32, COL_WHITE, "NUON probe");

    if (out_init() < 0)
        DebugWS(screen.dmaFlags, screen.memP, 32, 48, COL_WHITE, "audio: out of memory");
    else
        send_run_header();

    for (;;)
        out_pump();
    return 0;
}
