/*
 * The probe's screen: a status area and data-cell pages.
 * Layout shared with host/nuonprobe/video.py.
 *
 * Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
 */
#ifndef PROBE_SCREEN_H
#define PROBE_SCREEN_H

#include "frame.h"

#define STATUS_ROWS        5
#define PAGE_PAYLOAD_WORDS 118 /* 472 bytes */
#define PAGE_FIELDS        6   /* how long each page stays up */

void screen_init(void);

/* Give the screen's memory back (the link build). */
void screen_fini(void);

/* The picture's DMA flags, and where it is. */
u32 screen_dma_flags(u32 *at);

/* The vertical filter the picture is shown with: 0, 2 or 4 taps. */
int screen_filter(void);

/* The overlay's DMA flags and where it is, and what _VidConfig gave back
   for it (-1 if there is none). */
int screen_overlay(u32 *flags, u32 *at);

/* Replace one status row (0 to STATUS_ROWS-1). */
void screen_status(const char *line, int row);

/* Draw one page now. n is at most PAGE_PAYLOAD_WORDS. */
void screen_page(const u32 *payload, int n, unsigned page_seq);

/* Queue words for paged display; blocks (pumping) while the queue is full. */
void screen_queue_words(const u32 *w, int n);

/* Show the next page once the current one has been up long enough. */
void screen_pump(void);

/* Words still waiting to be shown. */
int screen_pending(void);

#endif
