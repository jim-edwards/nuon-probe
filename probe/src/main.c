/*
 * NUON probe disc: boot sequence.
 *
 * Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
 */

#include <nuon/dma.h>
#include <nuon/mutil.h>
#include <nuon/bios.h>
#include <nuon/mml2d.h>

#define SCREEN_W 720
#define SCREEN_H 480

/* YCrCb colours */
#define COL_BLACK 0x10808000
#define COL_WHITE 0xEB808000
#define COL_GREY  0x60808000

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

int main(void)
{
    mmlPowerUpGraphics(&sys_res);
    mmlInitGC(&gc, &sys_res);
    mmlInitDisplayPixmaps(&screen, &sys_res, SCREEN_W, SCREEN_H, e888Alpha, 1, 0);
    test_card();
    mmlSimpleVideoSetup(&screen, &sys_res, eTwoTapVideoFilter);
    DebugWS(screen.dmaFlags, screen.memP, 32, 32, COL_WHITE, "NUON probe");

    for (;;)
        ;
    return 0;
}
