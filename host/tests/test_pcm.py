# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
import struct
import tempfile
import unittest
import wave
from pathlib import Path

from nuonprobe.frames import CHANNEL_TEST, FrameDecoder, channel_pattern, encode_frame
from nuonprobe.pcm import (check_channel, samples_to_words, swap_words, words_from_raw,
                           words_from_wav, words_to_samples)

LEAD = 10000


def capture():
    return [0] * LEAD + encode_frame(0, CHANNEL_TEST, channel_pattern()) + [0] * 100


def scaled(words, factor):
    return samples_to_words([int(s * factor) for s in words_to_samples(words)])


def resampled(words, src=48000, dst=44100):
    samples = words_to_samples(words)
    left, right = samples[0::2], samples[1::2]
    n = int(len(left) * dst / src)
    out = []
    for i in range(n):
        pos = i * src / dst
        j = int(pos)
        f = pos - j
        k = min(j + 1, len(left) - 1)
        out.append(int(left[j] * (1 - f) + left[k] * f))
        out.append(int(right[j] * (1 - f) + right[k] * f))
    return samples_to_words(out)


class ChannelTestTest(unittest.TestCase):
    def test_exact(self):
        report = check_channel(capture())
        self.assertTrue(report.exact)
        self.assertFalse(report.swapped)
        self.assertEqual(report.offset, LEAD)

    def test_attenuated(self):
        report = check_channel(scaled(capture(), 0.5))
        self.assertFalse(report.exact)
        self.assertIn("scaled", report.reason)

    def test_resampled(self):
        report = check_channel(resampled(capture()))
        self.assertFalse(report.exact)

    def test_swapped(self):
        words = swap_words(capture())
        report = check_channel(words)
        self.assertTrue(report.exact)
        self.assertTrue(report.swapped)
        frames = FrameDecoder().feed(swap_words(words))
        self.assertEqual(frames[0].payload, channel_pattern())

    def test_absent(self):
        report = check_channel([0] * 5000)
        self.assertFalse(report.exact)
        self.assertIn("not found", report.reason)

    def test_wav_and_raw_agree(self):
        words = capture()
        samples = words_to_samples(words)
        with tempfile.TemporaryDirectory() as d:
            raw = Path(d) / "c.raw"
            raw.write_bytes(struct.pack(f"<{len(samples)}h", *samples))
            wav_path = Path(d) / "c.wav"
            with wave.open(str(wav_path), "wb") as w:
                w.setnchannels(2)
                w.setsampwidth(2)
                w.setframerate(48000)
                w.writeframes(raw.read_bytes())
            self.assertEqual(words_from_raw(raw), words)
            self.assertEqual(words_from_wav(wav_path), words)
