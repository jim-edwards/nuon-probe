#!/usr/bin/env python3
# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
"""Unpacks the Samsung DVD-N501 firmware update disc (NUON.CD), or a 2 MB
image of the player's flash (read from a player, or a MAME .nic11).

    python3 -I extract.py NUON.CD|FLASH.BIN OUTDIR

NUON.CD is a NUONROM-DISK holding nuon.n16 (boot splash) and nuon.run, a
signed ("Bles") COFF updater. The updater's data section holds, at +0xb04,
the complete 2 MB flash image the player runs from at $F0000000, and after
it the updater's own 32-bit YCrCb status screens.

The flash image keeps a NUONROM-DISK directory at flash+0x30000 whose
offsets count from the directory: hal, pe, target (COFF executables) and
ui.dat (the player's menus). COFF sections with flag 0x00010000 are raw
deflate streams; their header size is the compressed size.

Writes:
  flash.bin               the 2 MB flash image ($F0000000-$F01FFFFF), from
                          the update disc only
  flash/<name>            each directory entry as stored, plus boot (0-0x30000)
  flash/<name>.sections/  each COFF section, inflated, named name_vaddr.bin
  ui/                     the files in ui.dat, inflated
  images/                 ui.dat .npx images and the updater screens, as PPM
"""
import os
import struct
import sys
import zlib

FLASH_IN_DATA = 0xB04
FLASH_SIZE = 0x200000
DIR_OFFSET = 0x30000
COMPRESSED = 0x00010000


def nuonrom_entries(d, base=0):
    """{name: (offset, size)} of a NUONROM-DISK directory at base."""
    assert d[base:base + 12] == b"NUONROM-DISK", "not a NUONROM-DISK"
    out = {}
    for p in range(base + 0x20, base + 0x100, 0x20):
        name = d[p:p + 16].split(b"\0")[0].decode("latin-1")
        if not name:
            break
        out[name] = struct.unpack(">II", d[p + 16:p + 24])
    return out


def coff_sections(d):
    """[(name, vaddr, flags, stored bytes or None)] of a COFF image, which
    may be wrapped in a Bles header."""
    if d[:4] == b"Bles":
        d = d[struct.unpack(">H", d[0x52:0x54])[0]:]
    magic, n, _, _, _, opt, _ = struct.unpack(">HHIIIHH", d[:20])
    assert magic == 0x0120, "not a NUON COFF executable"
    out, off = [], 20 + opt
    for _ in range(n):
        (name, _, vaddr, size, ptr, _, _, _, _,
         flags) = struct.unpack(">8sIIIIIIIII", d[off:off + 44])
        off += 44
        out.append((name.split(b"\0")[0].decode("latin-1"), vaddr, flags,
                    d[ptr:ptr + size] if ptr and size else None))
    return out


def inflate(body):
    z = zlib.decompressobj(-15)
    return z.decompress(body)


def ycrcb_to_rgb(y, cr, cb):
    y, cr, cb = y - 16, cr - 128, cb - 128
    c = lambda v: max(0, min(255, int(v)))
    return bytes((c(1.164 * y + 1.596 * cr),
                  c(1.164 * y - 0.813 * cr - 0.392 * cb),
                  c(1.164 * y + 2.017 * cb)))


def write_ppm(path, w, h, rgb):
    save(path, b"P6 %d %d 255\n" % (w, h) + rgb)


def save(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def unpack_ui_dat(d, outdir):
    """ui.dat: [u32 4][u32 0][u32 end of names], then 12-byte entries
    (name offset, data offset, size) up to the first name. Bit 31 of size
    marks a zlib stream stored as [u32 length][stream]."""
    first_name = struct.unpack(">I", d[12:16])[0]
    files = {}
    for off in range(12, first_name, 12):
        no, do, sf = struct.unpack(">III", d[off:off + 12])
        name = d[no:d.index(b"\0", no)].decode("latin-1")
        if not name or name == "_main_" or name.endswith("/"):
            continue
        size = sf & 0x7FFFFFFF
        if sf & 0x80000000:
            clen = struct.unpack(">I", d[do:do + 4])[0]
            body = zlib.decompress(d[do + 4:do + 4 + clen])
            assert len(body) == size, name
        else:
            body = d[do:do + size]
        files[name] = body
        save(os.path.join(outdir, name), body)
    return files


def render_npx(npx, nct):
    """An .npx is [u16 1][u16 w][u16 h][..][u8 header length at 9] then
    w*h palette indices; an .nct is one byte then 256 x (Y, Cr, Cb, A)."""
    w, h = struct.unpack(">HH", npx[2:6])
    pal = [ycrcb_to_rgb(*nct[1 + i * 4:4 + i * 4]) for i in range(256)]
    px = npx[npx[9]:npx[9] + w * h]
    return w, h, b"".join(pal[p] for p in px)


def unpack_flash(flash, out):
    parts = {"boot": (0, DIR_OFFSET)}
    for name, (o, s) in nuonrom_entries(flash, DIR_OFFSET).items():
        parts[name] = (DIR_OFFSET + o, s)
    for name, (o, s) in parts.items():
        body = flash[o:o + s]
        save(os.path.join(out, "flash", name), body)
        print("flash+%06x %-8s %6x bytes" % (o, name, s))
        if body[:2] != b"\x01\x20":
            continue
        for sname, vaddr, flags, stored in coff_sections(body):
            if stored is None:
                continue
            raw = inflate(stored) if flags & COMPRESSED else stored
            save(os.path.join(out, "flash", name + ".sections",
                              "%s_%08x.bin" % (sname, vaddr)), raw)
            print("    %-8s %08x %6x%s" % (sname, vaddr, len(raw),
                                         " (inflated)" if flags & COMPRESSED
                                         else ""))

    o, s = parts["ui.dat"]
    files = unpack_ui_dat(flash[o:o + s], os.path.join(out, "ui"))
    print("ui.dat: %d files" % len(files))
    for name, body in files.items():
        if name.endswith(".npx"):
            nct = files[body[11:11 + body[10]].split(b"\0")[0].decode()]
            w, h, rgb = render_npx(body, nct)
            write_ppm(os.path.join(out, "images",
                                   os.path.basename(name)[:-4] + ".ppm"),
                      w, h, rgb)


def main():
    src, out = sys.argv[1], sys.argv[2]
    d = open(src, "rb").read()
    if len(d) == FLASH_SIZE and d[DIR_OFFSET:DIR_OFFSET + 12] == b"NUONROM-DISK":
        unpack_flash(d, out)
        return

    entries = nuonrom_entries(d)
    off, size = entries["nuon.run"]
    run = d[off:off + size]
    data = {n: b for n, _, _, b in coff_sections(run)}["data"]

    flash = data[FLASH_IN_DATA:FLASH_IN_DATA + FLASH_SIZE]
    save(os.path.join(out, "flash.bin"), flash)
    unpack_flash(flash, out)

    # The updater's screens: [u16 1][u16 w][u16 h][u16 fmt][u16 header
    # length] then w*h x (Y, Cr, Cb, 0).
    o, n = FLASH_IN_DATA + FLASH_SIZE + 0x10, 0
    while True:
        ver, w, h, _, hl = struct.unpack(">HHHHH", data[o:o + 10])
        if ver != 1:
            break
        px = data[o + hl:o + hl + w * h * 4]
        write_ppm(os.path.join(out, "images", "updater%d.ppm" % n), w, h,
                  b"".join(ycrcb_to_rgb(*px[i:i + 3])
                           for i in range(0, len(px), 4)))
        o, n = o + hl + w * h * 4, n + 1
    print("updater screens: %d" % n)


if __name__ == "__main__":
    main()
