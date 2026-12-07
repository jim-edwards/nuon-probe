/*
 * Frame CRC and the channel-test pattern.
 *
 * Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
 */
#include "frame.h"

static u32 crc_table[256];
static int crc_ready;

static void crc_init(void)
{
    u32 c;
    int n, k;

    for (n = 0; n < 256; n++) {
        c = n;
        for (k = 0; k < 8; k++)
            c = (c & 1) ? 0xEDB88320 ^ (c >> 1) : c >> 1;
        crc_table[n] = c;
    }
    crc_ready = 1;
}

/* Words are fed most significant byte first, as they sit in memory. */
u32 frame_crc32(u32 crc, const u32 *w, int n)
{
    int i, b;

    if (!crc_ready)
        crc_init();
    crc = ~crc;
    for (i = 0; i < n; i++)
        for (b = 24; b >= 0; b -= 8)
            crc = crc_table[(crc ^ (w[i] >> b)) & 0xFF] ^ (crc >> 8);
    return ~crc;
}

static u32 xorshift32(u32 x)
{
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    return x;
}

void frame_channel_pattern(u32 *out)
{
    u32 x = CHANNEL_SEED;
    int i;

    for (i = 0; i < 32; i++)
        out[i] = 1UL << i;
    for (i = 0; i < 32; i++)
        out[32 + i] = ~(1UL << i);
    for (i = 0; i < 64; i++)
        out[64 + i] = i * 0x01010101UL;
    for (i = 128; i < CHANNEL_PATTERN_WORDS; i++) {
        x = xorshift32(x);
        out[i] = x;
    }
}
