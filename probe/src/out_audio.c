/*
 * Framed output over the audio DMA buffer.
 *
 * The audio DMA loops over a 64 KB buffer. With the half interrupt armed,
 * an interrupt arrives once the first half has played; with the wrap
 * interrupt armed, once the second half has played. Each time, the half
 * that just played is refilled from a software queue (zeros when it runs
 * dry) and the other interrupt is armed.
 *
 * Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
 */
#include <nuon/bios.h>
#include <nuon/audio.h>
#include <nuon/cache.h>
#include <nuon/time.h>
#include "out_audio.h"
#include "screen.h"

#define DMA_BYTES  65536
#define HALF_WORDS (DMA_BYTES / 8)
#define FIFO_WORDS (2 * 48000 + 2048) /* a little over two seconds */

extern void audio_isr(void);
volatile long audio_irq_count;

static u32 *dma_buf;
static u32 *fifo;
static int fifo_head, fifo_tail, fifo_count;
static long irq_seen;
static long armed;
static long base_mode;
static long rate_hz;
static unsigned seq;
static int video_dumps;

/* If the audio interrupt stops (or never starts) while data is waiting,
   give up on audio after this long and carry on with the screen alone. */
#define AUDIO_WATCHDOG_US 5000000
static int audio_dead;
static long watch_count;
static u32 watch_since;

static u32 now_us(void)
{
    long secs = 0, usecs = 0;

    _TimeElapsed(&secs, &usecs);
    return (u32)secs * 1000000UL + (u32)usecs;
}

/* Call while waiting on the audio interrupt; returns 1 once audio is dead. */
static int audio_stalled(void)
{
    if (audio_dead)
        return 1;
    if (audio_irq_count != watch_count) {
        watch_count = audio_irq_count;
        watch_since = now_us();
    } else if (now_us() - watch_since > AUDIO_WATCHDOG_US) {
        audio_dead = 1;
        fifo_count = 0;
        screen_status("audio: no interrupts, results on screen only", 4);
    }
    return audio_dead;
}

static void refill(u32 *half)
{
    int i;

    for (i = 0; i < HALF_WORDS && fifo_count > 0; i++) {
        half[i] = fifo[fifo_tail];
        fifo_tail = (fifo_tail + 1) % FIFO_WORDS;
        fifo_count--;
    }
    for (; i < HALF_WORDS; i++)
        half[i] = 0;
    _DCacheSyncRegion(half, half + HALF_WORDS);
}

void out_pump(void)
{
    screen_pump();
    while (irq_seen != audio_irq_count) {
        irq_seen++;
        refill(armed == ENABLE_HALF_INT ? dma_buf : dma_buf + HALF_WORDS);
        armed = armed == ENABLE_HALF_INT ? ENABLE_WRAP_INT : ENABLE_HALF_INT;
        _AudioSetChannelMode(base_mode | armed);
    }
}

static void put_word(u32 w)
{
    while (fifo_count == FIFO_WORDS) {
        out_pump();
        if (audio_stalled())
            return;
    }
    if (audio_dead)
        return;
    fifo[fifo_head] = w;
    fifo_head = (fifo_head + 1) % FIFO_WORDS;
    fifo_count++;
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

    /* The screen is far slower than audio: it gets everything except the
       channel test and, unless asked, dumps. */
    if (type != FT_CHANNEL_TEST && (type != FT_DUMP_CHUNK || video_dumps)) {
        u32 sync = FRAME_SYNC;

        screen_queue_words(&sync, 1);
        screen_queue_words(head, 2);
        screen_queue_words(payload, n);
        screen_queue_words(&crc, 1);
    }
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
    video_dumps = on;
}

void out_flush(void)
{
    long target;

    while ((fifo_count > 0 && !audio_stalled()) || screen_pending() > 0)
        out_pump();
    /* The last data went into one half; it has played once both halves
       have been handed over again. */
    target = audio_irq_count + 2;
    while (audio_irq_count - target < 0 && !audio_stalled())
        out_pump();
}

long out_rate(void)
{
    return rate_hz;
}

int out_init(void)
{
    long rates = _AudioQuerySampleRates();
    long rate_bit;
    int i;

    if (rates & RATE_48_KHZ) {
        rate_bit = RATE_48_KHZ;
        rate_hz = 48000;
    } else {
        rate_bit = RATE_44_1_KHZ;
        rate_hz = 44100;
    }

    dma_buf = _MemAlloc(DMA_BYTES, DMA_BYTES, kMemSDRAM);
    fifo = _MemAlloc(FIFO_WORDS * 4, 16, kMemSDRAM);
    if (!dma_buf || !fifo)
        return -1;
    for (i = 0; i < DMA_BYTES / 4; i++)
        dma_buf[i] = 0;
    _DCacheSyncRegion(dma_buf, dma_buf + DMA_BYTES / 4);

    _IntSetVector(kIntrAudio, audio_isr);
    _AudioSetSampleRate(rate_bit);
    _AudioSetDMABuffer(dma_buf);
    base_mode = STREAM_TWO_16_BIT | BUFFER_SIZE_64K | ENABLE_AUDIO_DMA;
    armed = ENABLE_HALF_INT;
    _AudioSetChannelMode(base_mode | armed);
    watch_count = audio_irq_count;
    watch_since = now_us();
    return 0;
}
