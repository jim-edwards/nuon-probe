/*
 * Tests that run as functions on the main MPE.
 *
 * Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
 */
#include <nuon/bios.h>
#include <nuon/mpe.h>
#include "frame.h"
#include "mpe.h"
#include "tests_self.h"

#define REG(a) (*(volatile u32 *)(a))

#define CONFIGA   0x20500FF0
#define CONFIGB   0x20500FF4
#define INTSRC    0x205000D0
#define INTCTL    0x205000F0
#define INTEN1    0x20500100
#define DCACHECTL 0x20500FF8
#define ICACHECTL 0x20500FFC

/* Memory areas the BIOS uses, as listed in Nuance's memory map. */
#define BIOS_TABLES      0x80000000
#define BIOS_TABLES_SIZE 0x10000
#define BIOS_RAM         0x80760000
#define BIOS_RAM_SIZE    0xA0000

#define BOOT_STATE_VALUES 13

static u32 boot_state[BOOT_STATE_VALUES];

void capture_boot_state(void)
{
    int n;

    boot_state[0] = REG(CONFIGA);
    boot_state[1] = REG(CONFIGB);
    boot_state[2] = REG(INTSRC);
    boot_state[3] = REG(INTEN1);
    boot_state[4] = REG(INTCTL);
    boot_state[5] = REG(DCACHECTL);
    boot_state[6] = REG(ICACHECTL);
    boot_state[7] = _MPEsAvailable(1);
    boot_state[8] = _MPEsAvailable(0);
    for (n = 0; n < 4; n++)
        boot_state[9 + n] = _MPEStatus(n);
}

void t_self_constants(u32 *values)
{
    values[0] = 0x12345678;
    values[1] = 0x9ABCDEF0;
}

void t_self_boot_state(u32 *values)
{
    int i;

    for (i = 0; i < BOOT_STATE_VALUES; i++)
        values[i] = boot_state[i];
}

/* mpectl: each MPE's through the runner's set-up, then MPE 1's through
   running a test. */
void t_self_mpectl(u32 *values)
{
    int step, n;

    for (step = 0; step < MPECTL_STEPS; step++)
        for (n = 0; n < 3; n++)
            values[step * 3 + n] = mpe_setup_mpectl[step][n];
    mpe_mpectl_steps(values + MPECTL_STEPS * 3);
}

void t_self_bios_memory(u32 *values)
{
    const u32 *tables = (const u32 *)BIOS_TABLES;
    int i;

    values[0] = frame_crc32(0, tables, BIOS_TABLES_SIZE / 4);
    values[1] = frame_crc32(0, (const u32 *)BIOS_RAM, BIOS_RAM_SIZE / 4);
    for (i = 0; i < 64; i++)
        values[2 + i] = tables[i];
}


/* The emulator streams audio far slower than the player, so its build
   dumps less. */
#ifdef PROBE_NUANCE
#define SELF_DUMP_CAP 0x10000
#else
#define SELF_DUMP_CAP 0x100000
#endif

static void dump_self(u32 *values, u32 base, u32 size)
{
    if (size > SELF_DUMP_CAP)
        size = SELF_DUMP_CAP;
    values[0] = size;
    values[1] = mpe_emit_dump(current_test_id, (const u32 *)base, size);
}

void t_self_dump_bios_tables(u32 *values)
{
    dump_self(values, BIOS_TABLES, BIOS_TABLES_SIZE);
}

void t_self_dump_bios_ram(u32 *values)
{
    dump_self(values, BIOS_RAM, BIOS_RAM_SIZE);
}
