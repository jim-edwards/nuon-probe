# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
"""Data pages on the probe's screen: rendering (for tests) and decoding captures.

The screen is 720x480. Below the status area sits a grid of 8x8-pixel cells,
86 columns by 46 rows, starting at (16, 96). Each corner of the grid holds a
reserved 5x5-cell block: a 3x3 white finder square inside a black ring. The
remaining 3856 cells carry 480 bytes, row by row, most significant bit first:

    page_seq (u16), len (u16), payload (len bytes, zero-padded to 472), CRC-32

The CRC (zlib) covers the first 476 bytes. Payloads are runs of frame words,
so pages_to_words() turns a set of pages back into the frame stream.
"""

import struct
import subprocess
import zlib
from dataclasses import dataclass

SCREEN_W, SCREEN_H = 720, 480
CELL = 8
GRID_X0, GRID_Y0 = 16, 96
COLS, ROWS = 86, 46
FINDER_BLOCK = 5
PAGE_BYTES = 480
PAGE_PAYLOAD_BYTES = 472
STATUS_Y0, STATUS_Y1 = 16, 96

BLACK, WHITE, GREY = 0, 255, 96


@dataclass
class GrayImage:
    width: int
    height: int
    pixels: bytes


@dataclass
class Page:
    page_seq: int
    payload: bytes


def _reserved(c, r):
    near_x = c < FINDER_BLOCK or c >= COLS - FINDER_BLOCK
    near_y = r < FINDER_BLOCK or r >= ROWS - FINDER_BLOCK
    return near_x and near_y


DATA_CELLS = [(c, r) for r in range(ROWS) for c in range(COLS) if not _reserved(c, r)]
assert len(DATA_CELLS) >= PAGE_BYTES * 8

# Finder corners: top-left cell of each white 3x3 square.
FINDER_CELLS = [(1, 1), (COLS - 4, 1), (1, ROWS - 4), (COLS - 4, ROWS - 4)]


def _finder_nominal(i):
    c, r = FINDER_CELLS[i]
    return GRID_X0 + c * CELL + 12, GRID_Y0 + r * CELL + 12  # centre


def page_bytes(payload, page_seq):
    if len(payload) > PAGE_PAYLOAD_BYTES:
        raise ValueError("payload too long for one page")
    body = struct.pack(">HH", page_seq & 0xFFFF, len(payload)) + payload
    body += bytes(PAGE_PAYLOAD_BYTES - len(payload))
    return body + struct.pack(">I", zlib.crc32(body))


def render_page(payload, page_seq):
    """The screen as the probe draws it, at full contrast."""
    px = bytearray(SCREEN_W * SCREEN_H)
    for y in range(STATUS_Y0, STATUS_Y1):
        px[y * SCREEN_W + 16:y * SCREEN_W + SCREEN_W - 16] = bytes([GREY]) * (SCREEN_W - 32)

    def fill(c, r, v):
        x0, y0 = GRID_X0 + c * CELL, GRID_Y0 + r * CELL
        for y in range(y0, y0 + CELL):
            px[y * SCREEN_W + x0:y * SCREEN_W + x0 + CELL] = bytes([v]) * CELL

    data = page_bytes(payload, page_seq)
    for i, (c, r) in enumerate(DATA_CELLS[:PAGE_BYTES * 8]):
        if data[i >> 3] >> (7 - (i & 7)) & 1:
            fill(c, r, WHITE)
    for fc, fr in FINDER_CELLS:
        for r in range(fr, fr + 3):
            for c in range(fc, fc + 3):
                fill(c, r, WHITE)
    return GrayImage(SCREEN_W, SCREEN_H, bytes(px))


def _resample(img):
    """Area-average (or stretch) to 720x480."""
    if (img.width, img.height) == (SCREEN_W, SCREEN_H):
        return img
    sw, sh = img.width, img.height
    out = bytearray(SCREEN_W * SCREEN_H)
    xs = [(x * sw // SCREEN_W, max(x * sw // SCREEN_W + 1, (x + 1) * sw // SCREEN_W))
          for x in range(SCREEN_W)]
    for y in range(SCREEN_H):
        y0 = y * sh // SCREEN_H
        y1 = max(y0 + 1, (y + 1) * sh // SCREEN_H)
        rows = [img.pixels[yy * sw:(yy + 1) * sw] for yy in range(y0, y1)]
        for x, (x0, x1) in enumerate(xs):
            total = 0
            for row in rows:
                total += sum(row[x0:x1])
            out[y * SCREEN_W + x] = total // ((x1 - x0) * (y1 - y0))
    return GrayImage(SCREEN_W, SCREEN_H, bytes(out))


def _threshold(img):
    grid = []
    for y in range(GRID_Y0, GRID_Y0 + ROWS * CELL, 2):
        grid.extend(img.pixels[y * SCREEN_W + GRID_X0:y * SCREEN_W + GRID_X0 + COLS * CELL:2])
    grid.sort()
    # The finder squares are always white, so the brightest half percent of
    # the grid is white even when the payload is nearly all zeros.
    lo, hi = grid[len(grid) // 50], grid[len(grid) * 995 // 1000]
    if hi - lo < 40:
        return None
    return (lo + hi) // 2


def _integral(bits, w, h):
    ii = [0] * ((w + 1) * (h + 1))
    for y in range(h):
        run = 0
        base, prev = (y + 1) * (w + 1), y * (w + 1)
        for x in range(w):
            run += bits[y * w + x]
            ii[base + x + 1] = ii[prev + x + 1] + run
    return ii


def _box(ii, w, x0, y0, x1, y1):
    W = w + 1
    return ii[y1 * W + x1] - ii[y0 * W + x1] - ii[y1 * W + x0] + ii[y0 * W + x0]


def _find_finder(img, thr, i, search=24):
    nx, ny = _finder_nominal(i)
    x0, y0 = max(0, nx - 12 - search - 8), max(0, ny - 12 - search - 8)
    x1, y1 = min(SCREEN_W, nx + 12 + search + 8), min(SCREEN_H, ny + 12 + search + 8)
    w, h = x1 - x0, y1 - y0
    bits = [1 if img.pixels[(y0 + y) * SCREEN_W + x0 + x] > thr else 0
            for y in range(h) for x in range(w)]
    ii = _integral(bits, w, h)
    best = None
    for ty in range(8, h - 32):
        for tx in range(8, w - 32):
            inner = _box(ii, w, tx, ty, tx + 24, ty + 24)
            ring = _box(ii, w, tx - 8, ty - 8, tx + 32, ty + 32) - inner
            score = inner - ring
            if best is None or score > best[0]:
                best = (score, inner, ring, tx, ty)
    if best is None:
        return None
    _, inner, ring, tx, ty = best
    if inner < 0.8 * 576 or ring > 0.2 * (1600 - 576):
        return None
    return x0 + tx + 12, y0 + ty + 12


def _cell_centres(finders):
    (tlx, tly), (trx, try_), (blx, bly), (brx, bry) = finders
    n0x, n0y = _finder_nominal(0)
    n3x, n3y = _finder_nominal(3)
    out = []
    for c, r in DATA_CELLS[:PAGE_BYTES * 8]:
        u = (GRID_X0 + c * CELL + 4 - n0x) / (n3x - n0x)
        v = (GRID_Y0 + r * CELL + 4 - n0y) / (n3y - n0y)
        top_x, top_y = tlx + (trx - tlx) * u, tly + (try_ - tly) * u
        bot_x, bot_y = blx + (brx - blx) * u, bly + (bry - bly) * u
        out.append((round(top_x + (bot_x - top_x) * v), round(top_y + (bot_y - top_y) * v)))
    return out


def _read_bits(img, thr, centres):
    px, w = img.pixels, SCREEN_W
    data = bytearray(PAGE_BYTES)
    for i, (x, y) in enumerate(centres):
        if not (2 <= x < SCREEN_W - 2 and 2 <= y < SCREEN_H - 2):
            return None
        total = 0
        for yy in range(y - 2, y + 2):
            total += sum(px[yy * w + x - 2:yy * w + x + 2])
        if total > thr * 16:
            data[i >> 3] |= 0x80 >> (i & 7)
    return bytes(data)


def decode_image(img):
    """One captured screen to a Page, or None if no valid page is on it."""
    img = _resample(img)
    thr = _threshold(img)
    if thr is None:
        return None
    finders = [_find_finder(img, thr, i) for i in range(4)]
    if None in finders:
        return None
    data = _read_bits(img, thr, _cell_centres(finders))
    if data is None or zlib.crc32(data[:476]) != struct.unpack(">I", data[476:])[0]:
        return None
    seq, n = struct.unpack(">HH", data[:4])
    if n > PAGE_PAYLOAD_BYTES:
        return None
    return Page(seq, data[4:4 + n])


_NOMINAL_CENTRES = [(GRID_X0 + c * CELL + 4, GRID_Y0 + r * CELL + 4) for c, r in DATA_CELLS]


def _signature(img):
    px = img.pixels
    return bytes(px[y * SCREEN_W + x] >> 6 for x, y in _NOMINAL_CENTRES)


def decode_frames_from_video(path):
    """Every distinct page in a video capture, in the order first seen."""
    proc = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-i", str(path), "-vf",
         f"scale={SCREEN_W}:{SCREEN_H}:flags=area", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        stdout=subprocess.PIPE)
    size = SCREEN_W * SCREEN_H
    pages, seen, last_sig = [], set(), None
    try:
        while True:
            frame = proc.stdout.read(size)
            if len(frame) < size:
                break
            img = GrayImage(SCREEN_W, SCREEN_H, frame)
            sig = _signature(img)
            if sig == last_sig:
                continue
            last_sig = sig
            page = decode_image(img)
            if page is not None and (page.page_seq, page.payload) not in seen:
                seen.add((page.page_seq, page.payload))
                pages.append(page)
    finally:
        proc.stdout.close()
        proc.wait()
    return pages


def pages_to_words(pages):
    data = b"".join(p.payload for p in sorted(pages, key=lambda p: p.page_seq))
    n = len(data) // 4
    return list(struct.unpack(f">{n}I", data[:n * 4]))
