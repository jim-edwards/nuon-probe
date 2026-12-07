/*
 * The resident monitor.
 *
 * The link adapter sits on controller port 1 (port 2 only transfers when
 * port 1 does). The controller registers belong to the miscellaneous IO
 * block, reached over the Communication Bus. To fetch a word, the monitor
 * sends the command POLL_CMD and reads the reply; a null reply means the
 * host has nothing queued. Words to the host go out as port data.
 *
 * Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
 */
#include <nuon/bios.h>
#include <nuon/cache.h>
#include <nuon/comm.h>
#include <nuon/joystick.h>
#include <nuon/msprintf.h>
#include <nuon/mpe.h>
#include <nuon/mutil.h>
#include <nuon/time.h>
#include "frame.h"
#include "monitor.h"
#include "mpe.h"
#include "out_audio.h"
#include "screen.h"

#define COMM_MISCIO 69
#define IO_WRITE    0x80000000UL

#define CTRL_CMD1   0x0200
#define CTRL_SDATA1 0x0201
#define CTRL_STAT1  0x0202
#define CTRL_RDATA1 0x0203

#define STAT_TXFULL (1UL << 31)
#define STAT_RXFULL (1UL << 30)
#define STAT_RXNULL (1UL << 29)
#define STAT_RXOVER (1UL << 15) /* sticky; writing a one clears it */

#define POLL_CMD          0x4E504F4C /* "NPOL" */
/* 54 MHz / 540 = a 100 kHz bus clock, the low end of the rate controllers
   are known to run at. SET_CLOCK changes it. */
#define HALF_PERIOD       270
#define IO_TIMEOUT_US     2000
#define IDLE_POLL_US      100000

#define CMD_PING      0x40
#define CMD_READ      0x41
#define CMD_WRITE     0x42
#define CMD_RUN       0x43
#define CMD_STOP      0x44
#define CMD_STATE     0x45
#define CMD_SET_CLOCK 0x46
#define CMD_JUMP      0x47

#define MAX_WORDS 1000

static u32 now_us(void)
{
    long secs = 0, usecs = 0;

    _TimeElapsed(&secs, &usecs);
    return (u32)secs * 1000000UL + (u32)usecs;
}

static void io_write(u32 reg, u32 value)
{
    long pkt[4];

    pkt[0] = IO_WRITE | reg;
    pkt[1] = value;
    pkt[2] = pkt[3] = 0;
    _CommSend(COMM_MISCIO, pkt);
}

/* Bounded, unlike CommSendRecv: with no reply it gives up. */
static int io_read(u32 reg, u32 *value)
{
    long pkt[4];
    int info;
    u32 t0;

    pkt[0] = reg;
    pkt[1] = pkt[2] = pkt[3] = 0;
    _CommSend(COMM_MISCIO, pkt);
    t0 = now_us();
    while (now_us() - t0 < IO_TIMEOUT_US) {
        /* only the IO-read reply for this register: status 0 in bits 1-0,
           the register in bits 31-16 (not forwarded controller data) */
        if (_CommRecvInfoQuery(&info, pkt) == COMM_MISCIO && (pkt[0] & 3) == 0 &&
            ((u32)pkt[0] >> 16) == reg) {
            *value = pkt[1];
            return 1;
        }
    }
    return 0;
}

/* Wait for the port's receive buffer to fill; 0 on timeout. */
static int wait_rx(u32 *st)
{
    u32 t0 = now_us();

    do {
        if (!io_read(CTRL_STAT1, st))
            return 0;
    } while (!(*st & STAT_RXFULL) && now_us() - t0 < IO_TIMEOUT_US);
    return (*st & STAT_RXFULL) != 0;
}

/* Every transfer the player starts gets a response, null or not, and each
   response has to be read out of RData or the next one is lost. */
static u32 half_period = HALF_PERIOD;

static int port_poll(u32 *word)
{
    u32 st = 0, stale;

    if (io_read(CTRL_STAT1, &st) && (st & STAT_RXFULL))
        io_read(CTRL_RDATA1, &stale);
    io_write(CTRL_STAT1, half_period | STAT_RXOVER);
    io_write(CTRL_CMD1, POLL_CMD);
    if (!wait_rx(&st))
        return 0;
    if (!io_read(CTRL_RDATA1, word))
        return 0;
    return !(st & STAT_RXNULL);
}

static int port_send(u32 word)
{
    u32 st = STAT_TXFULL, t0 = now_us(), response;

    while (st & STAT_TXFULL) {
        if (!io_read(CTRL_STAT1, &st) || now_us() - t0 > IO_TIMEOUT_US)
            return 0;
    }
    io_write(CTRL_SDATA1, word);
    if (wait_rx(&st))
        io_read(CTRL_RDATA1, &response);
    return 1;
}

wire_ops monitor_wire = { port_poll, port_send };

static u32 reply[1 + 3 + MAX_WORDS];
static u32 wire_seq;
static u32 bounce[MAX_WORDS + 32] __attribute__((aligned(128)));

static void send_reply(int n)
{
    u32 head[2], crc;
    int i;

    out_frame(FT_MONITOR_REPLY, reply, n);

    head[0] = (wire_seq++ & 0xFFFF) << 16 | (u32)FT_MONITOR_REPLY << 8;
    head[1] = n;
    crc = frame_crc32(frame_crc32(0, head, 2), reply, n);
    if (!monitor_wire.send(FRAME_SYNC) || !monitor_wire.send(head[0]) ||
        !monitor_wire.send(head[1]))
        return;
    for (i = 0; i < n; i++)
        if (!monitor_wire.send(reply[i]))
            return;
    monitor_wire.send(crc);
}

static int other_mpe(u32 addr)
{
    return addr >= 0x20800000 && addr < 0x22000000 ? (int)((addr - 0x20000000) >> 23) : -1;
}

static int do_read(u32 addr, u32 n)
{
    int m = other_mpe(addr), i;

    if (n > MAX_WORDS)
        n = MAX_WORDS;
    if (m > 0) {
        CopyFromMPE(m, bounce, (void *)(0x20000000 | (addr & 0x7FFFFF)), n * 4);
        _DCacheInvalidateRegion(bounce, bounce + n + 32);
        for (i = 0; i < (int)n; i++)
            reply[1 + i] = bounce[i];
    } else {
        const u32 *p = (const u32 *)addr;

        _DCacheSyncRegion((void *)p, (void *)(p + n));
        _DCacheInvalidateRegion((void *)p, (void *)(p + n));
        for (i = 0; i < (int)n; i++)
            reply[1 + i] = p[i];
    }
    return 1 + n;
}

static void handle(int cmd, const u32 *p, int n)
{
    const u32 *a = p + 1;
    int argc = n - 1, k = 1, i;

    if (n < 1)
        return;
    reply[0] = p[0];
    switch (cmd) {
    case CMD_PING:
        for (i = 0; i < argc && i < MAX_WORDS; i++)
            reply[k++] = a[i];
        break;
    case CMD_READ:
        if (argc >= 2)
            k = do_read(a[0], a[1]);
        break;
    case CMD_WRITE:
        if (argc >= 1) {
            u32 *dst = (u32 *)a[0];

            for (i = 1; i < argc; i++)
                dst[i - 1] = a[i];
            _DCacheSyncRegion(dst, dst + argc - 1);
            reply[k++] = argc - 1;
        }
        break;
    case CMD_RUN:
        if (argc >= 6) {
            suite_entry e;
            u32 elapsed = 0;

            e.id = 0xF0000000UL | (p[0] & 0xFFFF);
            e.entry = a[1];
            e.end = a[2];
            e.mpe = a[0];
            e.nvalues = a[3] < MAX_WORDS ? a[3] : MAX_WORDS;
            e.kind = a[5];
            e.timeout_us = a[4];
            e.partner_mpe = MPE_SELF;
            e.partner_entry = e.partner_end = 0;
            reply[1] = mpe_run_test(&e, reply + 3, MAX_WORDS, e.timeout_us, &elapsed);
            reply[2] = elapsed;
            k = 3 + (reply[1] == ST_OK ? (int)e.nvalues : 0);
        }
        break;
    case CMD_STOP:
        if (argc >= 1 && a[0] < 3)
            _MPEStop(a[0]);
        break;
    case CMD_STATE:
        if (argc >= 1 && a[0] < 4) {
            static const u32 regs[5] = { 0x20500000, 0x20500010, 0x205000D0, 0x205000F0,
                                         0x20500100 };
            for (i = 0; i < 5; i++)
                reply[k++] = _MPEReadRegister(a[0], (void *)regs[i]);
        }
        break;
    case CMD_SET_CLOCK:
        if (argc >= 1 && (a[0] & 0xFFF)) {
            half_period = a[0] & 0xFFF;
            io_write(CTRL_STAT1, half_period | STAT_RXOVER);
        }
        break;
    case CMD_JUMP:
        if (argc >= 1) {
            send_reply(k);
            out_flush();
            ((void (*)(void))a[0])();
            return;
        }
        break;
    default:
        return;
    }
    send_reply(k);
}

/* Requests arrive as frames, a word at a time. */
static u32 rx[4 + FRAME_MAX_PAYLOAD];
static int rx_n;

static void feed(u32 w)
{
    u32 n;

    if (rx_n == 0 && w != FRAME_SYNC)
        return;
    rx[rx_n++] = w;
    if (rx_n < 3)
        return;
    n = rx[2];
    if (n > FRAME_MAX_PAYLOAD) {
        rx_n = 0;
        return;
    }
    if (rx_n < 4 + (int)n)
        return;
    if (frame_crc32(0, rx + 1, 2 + n) == rx[3 + n])
        handle((rx[1] >> 8) & 0xFF, rx + 3, n);
    rx_n = 0;
}

void monitor_run(void)
{
    char line[SPRINTF_MAX];
    u32 w, last = 0, st;
    int linked = 0;

    screen_status("monitor: waiting on controller port 1", 3);
    out_log("monitor: waiting");
    /* The BIOS polls the controllers every millisecond by default; slow it
       right down so it stays off the wire. This also takes over the port
       configuration shared with port 2. */
    _ControllerPollRate(1023);
    /* Say whether the IO block answered at all, and what clock the BIOS
       set (the low 12 bits): the first run shows both. */
    if (io_read(CTRL_STAT1, &st))
        msprintf(line, "monitor: ctrlStat1 %08lx", (long)st);
    else
        msprintf(line, "monitor: the IO block did not answer");
    out_log(line);
    io_write(CTRL_STAT1, half_period | STAT_RXOVER);
    for (;;) {
        out_pump();
        if (!linked && now_us() - last < IDLE_POLL_US)
            continue;
        last = now_us();
        while (monitor_wire.poll(&w)) {
            out_pump();
            if (!linked) {
                linked = 1;
                screen_status("monitor: linked", 3);
                out_log("monitor: linked");
            }
            feed(w);
        }
    }
}
