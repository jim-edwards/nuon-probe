/*
 * The probe's screen: a status area and data-cell pages.
 *
 * Below the status area is a grid of 8x8-pixel cells, 86 by 46, starting at
 * (16, 96). Each corner holds a 5x5-cell block with a white 3x3 finder
 * square. The other cells carry a 480-byte page row by row, most
 * significant bit first: page_seq and length (one word), 472 payload bytes,
 * then a CRC-32 of the first 476 bytes.
 *
 * Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
 */
#include <nuon/dma.h>
#include <nuon/mutil.h>
#include <nuon/bios.h>
#include <nuon/mml2d.h>
#include <nuon/video.h>
#include "screen.h"

#define SCREEN_W 720
#define SCREEN_H 480
#define CELL     8
#define GRID_X0  16
#define GRID_Y0  96
#define COLS     86
#define ROWS     46
#define BLOCK    5
#define STATUS_Y0 16
#define ROW_H     14

#define PAGE_WORDS 120
#define QUEUE_WORDS 65536

/* YCrCb colours */
#define COL_BLACK 0x10808000
#define COL_WHITE 0xEB808000
#define COL_GREY  0x60808000

static mmlSysResources sys_res;
static mmlGC gc;
static mmlDisplayPixmap screen;
#ifdef PROBE_OVERLAY
static mmlDisplayPixmap overlay;
#endif
/* what _VidConfig gave back for the overlay, or -1 */
static int overlay_status = -1;
#ifndef PROBE_VFILTER
#define PROBE_VFILTER eTwoTapVideoFilter
#endif

static u32 *queue;
static int q_head, q_tail, q_count;
static unsigned next_page_seq;
static long last_page_field;

/* Set once the pixmap is there, and cleared when it is given back: a DMA
   to a pixmap the allocator could not find room for would go to address 0. */
static int drawable;

static void fill_block(int x, int y, long colour)
{
    if (!drawable)
        return;
    _DMABiLinear(screen.dmaFlags | DMA_DIRECT_BIT, screen.memP,
                 (8 << 16) | x, (8 << 16) | y, (void *)colour);
}

static void fill_cell(int c, int r, long colour)
{
    fill_block(GRID_X0 + c * CELL, GRID_Y0 + r * CELL, colour);
}

static int reserved(int c, int r)
{
    return (c < BLOCK || c >= COLS - BLOCK) && (r < BLOCK || r >= ROWS - BLOCK);
}

static void draw_finder(int c0, int r0)
{
    int c, r;

    for (r = r0; r < r0 + 3; r++)
        for (c = c0; c < c0 + 3; c++)
            fill_cell(c, r, COL_WHITE);
}

void screen_init(void)
{
    int x, y;

    mmlPowerUpGraphics(&sys_res);
    mmlInitGC(&gc, &sys_res);
#ifdef PROBE_SCREEN16
    mmlInitDisplayPixmaps(&screen, &sys_res, SCREEN_W, SCREEN_H, e655, 1, 0);
#else
    mmlInitDisplayPixmaps(&screen, &sys_res, SCREEN_W, SCREEN_H, e888Alpha, 1, 0);
#endif
    drawable = screen.memP != 0;
    for (y = 0; y < SCREEN_H; y += 8)
        for (x = 0; x < SCREEN_W; x += 8) {
            int status = y >= STATUS_Y0 && y < GRID_Y0 && x >= 16 && x < SCREEN_W - 16;
            fill_block(x, y, status ? COL_GREY : COL_BLACK);
        }
    draw_finder(1, 1);
    draw_finder(COLS - 4, 1);
    draw_finder(1, ROWS - 4);
    draw_finder(COLS - 4, ROWS - 4);
    if (drawable)
        mmlSimpleVideoSetup(&screen, &sys_res, PROBE_VFILTER);
#ifdef PROBE_OVERLAY
    /* a 16-bit overlay as large as the picture, over it */
    mmlInitDisplayPixmaps(&overlay, &sys_res, SCREEN_W, SCREEN_H, e655, 1, 0);
    if (drawable && overlay.memP) {
        VidDisplay display;
        VidChannel channels[2];
        int i;

        _VidQueryConfig(&display);
        for (i = 0; i < 2; i++) {
            VidChannel *c = &channels[i];

            /* the overlay takes no clusters */
            c->dmaflags = i ? overlay.dmaFlags & ~(1L << 11) : screen.dmaFlags;
            c->base = i ? overlay.memP : screen.memP;
            c->dest_xoff = c->dest_yoff = -1;
            c->dest_width = SCREEN_W;
            c->dest_height = SCREEN_H;
            c->src_xoff = c->src_yoff = 0;
            c->src_width = SCREEN_W << 16;
            c->src_height = SCREEN_H << 16;
            c->clut_select = 0;
            c->alpha = 0x80;
            c->vfilter = PROBE_VFILTER;
            c->hfilter = VID_HFILTER_NONE;
            c->reserved[0] = c->reserved[1] = c->reserved[2] = c->reserved[3] = c->reserved[4] = 0;
        }
        overlay_status = _VidConfig(&display, &channels[0], &channels[1], 0);
    }
#endif

#ifndef PROBE_LINK
    /* the link build shows no data pages */
    queue = _MemAlloc(QUEUE_WORDS * 4, 16, kMemSDRAM);
#endif
    last_page_field = _VidSync(-1) - PAGE_FIELDS;
}

u32 screen_dma_flags(u32 *at)
{
    *at = (u32)screen.memP;
    return screen.dmaFlags;
}

int screen_filter(void)
{
    return PROBE_VFILTER;
}

int screen_overlay(u32 *flags, u32 *at)
{
#ifdef PROBE_OVERLAY
    *flags = overlay.dmaFlags;
    *at = (u32)overlay.memP;
#else
    *flags = *at = 0;
#endif
    return overlay_status;
}

void screen_fini(void)
{
    if (queue)
        _MemFree(queue);
    queue = 0;
    q_count = 0;
    if (drawable)
        mmlReleasePixmaps((mmlPixmap *)&screen, &sys_res, 1);
    drawable = 0;
#ifdef PROBE_OVERLAY
    if (overlay.memP)
        mmlReleasePixmaps((mmlPixmap *)&overlay, &sys_res, 1);
    overlay.memP = 0;
#endif
}

void screen_status(const char *line, int row)
{
    int x, y = STATUS_Y0 + row * ROW_H;

    if (row < 0 || row >= STATUS_ROWS)
        return;
    /* clear the row's 14-pixel band, then draw the text */
    for (x = 16; x < SCREEN_W - 16; x += 8) {
        fill_block(x, y, COL_GREY);
        fill_block(x, y + 6, COL_GREY);
    }
    if (drawable)
        DebugWS(screen.dmaFlags, screen.memP, 24, y + 1, COL_WHITE, line);
}

void screen_page(const u32 *payload, int n, unsigned page_seq)
{
    u32 page[PAGE_WORDS];
    int i, c, r, bit;

    page[0] = (u32)(page_seq & 0xFFFF) << 16 | (u32)(n * 4);
    for (i = 0; i < PAGE_PAYLOAD_WORDS; i++)
        page[1 + i] = i < n ? payload[i] : 0;
    page[PAGE_WORDS - 1] = frame_crc32(0, page, PAGE_WORDS - 1);

    bit = 0;
    for (r = 0; r < ROWS; r++)
        for (c = 0; c < COLS; c++) {
            long colour = COL_BLACK;

            if (reserved(c, r))
                continue;
            if (bit < PAGE_WORDS * 32 &&
                (page[bit >> 5] >> (31 - (bit & 31)) & 1))
                colour = COL_WHITE;
            fill_cell(c, r, colour);
            bit++;
        }
}

void screen_queue_words(const u32 *w, int n)
{
    int i;

    if (!queue)
        return;
    for (i = 0; i < n; i++) {
        while (q_count == QUEUE_WORDS)
            screen_pump();
        queue[q_head] = w[i];
        q_head = (q_head + 1) % QUEUE_WORDS;
        q_count++;
    }
}

void screen_pump(void)
{
    u32 payload[PAGE_PAYLOAD_WORDS];
    long field = _VidSync(-1);
    int n;

    if (q_count == 0 || field - last_page_field < PAGE_FIELDS)
        return;
    for (n = 0; n < PAGE_PAYLOAD_WORDS && q_count > 0; n++) {
        payload[n] = queue[q_tail];
        q_tail = (q_tail + 1) % QUEUE_WORDS;
        q_count--;
    }
    screen_page(payload, n, next_page_seq++);
    last_page_field = field;
}

int screen_pending(void)
{
    return q_count;
}
