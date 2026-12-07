# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
import random
import subprocess
import tempfile
import unittest
from pathlib import Path

from nuonprobe.video import (PAGE_PAYLOAD_BYTES, GrayImage, decode_frames_from_video,
                             decode_image, pages_to_words, render_page)


def payload(n, seed=3):
    rng = random.Random(seed)
    return bytes(rng.getrandbits(8) for _ in range(n))


def scale_nearest(img, w, h):
    px = bytearray(w * h)
    for y in range(h):
        sy = y * img.height // h
        row = img.pixels[sy * img.width:(sy + 1) * img.width]
        for x in range(w):
            px[y * w + x] = row[x * img.width // w]
    return GrayImage(w, h, bytes(px))


def video_levels_with_noise(img, seed=7):
    rng = random.Random(seed)
    out = bytearray(len(img.pixels))
    for i, v in enumerate(img.pixels):
        v = 16 + v * 219 // 255 + rng.randint(-20, 20)
        out[i] = max(0, min(255, v))
    return GrayImage(img.width, img.height, bytes(out))


def shifted(img, dx, dy):
    px = bytearray(img.width * img.height)
    for y in range(img.height):
        for x in range(img.width):
            sx, sy = x - dx, y - dy
            if 0 <= sx < img.width and 0 <= sy < img.height:
                px[y * img.width + x] = img.pixels[sy * img.width + sx]
    return GrayImage(img.width, img.height, bytes(px))


class CellDecodeTest(unittest.TestCase):
    def test_clean_roundtrip(self):
        data = payload(PAGE_PAYLOAD_BYTES)
        page = decode_image(render_page(data, 17))
        self.assertIsNotNone(page)
        self.assertEqual((page.page_seq, page.payload), (17, data))

    def test_short_payload(self):
        page = decode_image(render_page(b"\x01\x02\x03\x04", 2))
        self.assertEqual(page.payload, b"\x01\x02\x03\x04")

    def test_scaled_noisy_capture(self):
        data = payload(PAGE_PAYLOAD_BYTES, seed=4)
        img = video_levels_with_noise(scale_nearest(render_page(data, 5), 1920, 1080))
        page = decode_image(img)
        self.assertIsNotNone(page)
        self.assertEqual(page.payload, data)

    def test_offset_capture(self):
        data = payload(100)
        page = decode_image(shifted(render_page(data, 9), 7, 5))
        self.assertIsNotNone(page)
        self.assertEqual(page.payload, data)

    def test_corrupted_rejected(self):
        img = render_page(payload(PAGE_PAYLOAD_BYTES), 1)
        px = bytearray(img.pixels)
        rng = random.Random(11)
        for _ in range(30):  # invert 30 cells in the middle of the grid
            cx = 16 + 8 * rng.randrange(10, 70)
            cy = 96 + 8 * rng.randrange(10, 36)
            for y in range(cy, cy + 8):
                for x in range(cx, cx + 8):
                    px[y * img.width + x] ^= 0xFF
        self.assertIsNone(decode_image(GrayImage(img.width, img.height, bytes(px))))

    def test_blank_screen_is_not_a_page(self):
        self.assertIsNone(decode_image(GrayImage(720, 480, bytes(720 * 480))))

    def test_duplicate_pages(self):
        frames = [render_page(payload(40, seed=1), 1)] * 30 + [render_page(payload(40, seed=2), 2)] * 3
        with tempfile.TemporaryDirectory() as d:
            raw = Path(d) / "pages.gray"
            raw.write_bytes(b"".join(f.pixels for f in frames))
            video = Path(d) / "pages.mkv"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "gray",
                            "-s", "720x480", "-r", "30", "-i", str(raw), "-c:v", "ffv1",
                            str(video)], check=True)
            pages = decode_frames_from_video(video)
        self.assertEqual([p.page_seq for p in pages], [1, 2])

    def test_pages_to_words_orders_by_seq(self):
        pages = [decode_image(render_page(b"\x00\x00\x00\x02", 8)),
                 decode_image(render_page(b"\x00\x00\x00\x01", 7))]
        self.assertEqual(pages_to_words(pages), [1, 2])
