/*
 * Tests that run as functions on the main MPE.
 *
 * Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
 */
#include "frame.h"

void t_self_constants(u32 *values)
{
    values[0] = 0x12345678;
    values[1] = 0x9ABCDEF0;
}
