/*
 * Frame format shared with host/nuonprobe/frames.py.
 *
 * Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
 */
#ifndef PROBE_FRAME_H
#define PROBE_FRAME_H

typedef unsigned long u32;

#define FRAME_SYNC        0x4E50524F /* "NPRO" */
#define FRAME_MAX_PAYLOAD 1024

#define FT_CHANNEL_TEST  0x01
#define FT_RUN_HEADER    0x02
#define FT_RESULT        0x10
#define FT_DUMP_CHUNK    0x11
#define FT_LOG           0x12
#define FT_MONITOR_REPLY 0x20
#define FT_RUN_END       0x7F

#define CHANNEL_PATTERN_WORDS 512
#define CHANNEL_SEED          0x2545F491

/* zlib-style CRC-32: pass 0 to start, the previous result to continue. */
u32 frame_crc32(u32 crc, const u32 *w, int n);

void frame_channel_pattern(u32 *out);

#endif
