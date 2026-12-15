/*
 * Framed output kept in memory, for a probe loaded and run by a debugger
 * (the link build). The frames are the same as on S/PDIF; the host reads
 * probe_link to find them once the probe's main has returned.
 *
 * Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
 */
#include <nuon/bios.h>
#include <nuon/cache.h>
#include "out_audio.h"
#include "out_link.h"
#include "screen.h"

#define LOG_BYTES_MAX 0x200000
#define LOG_BYTES_MIN 0x40000
/* The allocator may keep its own words at the start of a block it frees. */
#define LOG_PAD_WORDS 64

probe_link_info probe_link = { PROBE_LINK_MAGIC };

static u32 *log_block;
static u32 *log_words;
static unsigned seq;

static void put_word(u32 w)
{
    if (probe_link.words < probe_link.capacity)
        log_words[probe_link.words++] = w;
    else
        probe_link.lost++;
}

void out_frame(int type, const u32 *payload, int n)
{
    u32 head[2];
    u32 crc;
    int i;

    head[0] = (u32)(seq++ & 0xFFFF) << 16 | (u32)(type & 0xFF) << 8;
    head[1] = n;
    crc = frame_crc32(0, head, 2);
    crc = frame_crc32(crc, payload, n);
    put_word(FRAME_SYNC);
    put_word(head[0]);
    put_word(head[1]);
    for (i = 0; i < n; i++)
        put_word(payload[i]);
    put_word(crc);
}

void out_pump(void)
{
    screen_pump();
}

void out_log(const char *text)
{
    u32 words[64];
    int i, n = 0;

    for (i = 0; i < 64; i++)
        words[i] = 0;
    for (i = 0; text[i] && i < 255; i++)
        words[i / 4] |= (u32)(unsigned char)text[i] << (24 - 8 * (i % 4));
    n = (i + 3) / 4;
    out_frame(FT_LOG, words, n);
}

void out_set_video_dumps(int on)
{
    (void)on;
}

void out_flush(void)
{
    if (log_words)
        _DCacheSyncRegion(log_words, log_words + probe_link.words);
}

long out_rate(void)
{
    return 0;
}

int out_init(void)
{
    u32 bytes;

    for (bytes = LOG_BYTES_MAX; bytes >= LOG_BYTES_MIN; bytes /= 2) {
        log_block = _MemAlloc(bytes, 256, kMemSDRAM);
        if (log_block)
            break;
    }
    if (!log_block)
        return -1;
    log_words = log_block + LOG_PAD_WORDS;
    probe_link.log = (u32)log_words;
    probe_link.capacity = bytes / 4 - LOG_PAD_WORDS;
    probe_link.words = 0;
    probe_link.lost = 0;
    probe_link.state = PROBE_LINK_RUNNING;
    return 0;
}

void out_link_finish(void)
{
    out_flush();
    probe_link.state = PROBE_LINK_DONE;
    /* The probe is stopped as main returns, before anything else can
       allocate the block again: the host reads the log from it then. */
    _MemFree(log_block);
}
