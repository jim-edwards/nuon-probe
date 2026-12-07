# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
"""Turning audio captures into the probe's word stream.

One stereo sample is one 32-bit word: left in bits 31-16, right in 15-0.
"""

import array
import sys
import wave
from dataclasses import dataclass
from pathlib import Path

from .frames import CHANNEL_TEST, SYNC, FrameDecoder, channel_pattern


def samples_to_words(samples):
    """Interleaved signed 16-bit samples (L, R, L, R...) to words."""
    return [(samples[i] & 0xFFFF) << 16 | (samples[i + 1] & 0xFFFF)
            for i in range(0, len(samples) - 1, 2)]


def words_to_samples(words):
    out = []
    for w in words:
        left, right = w >> 16, w & 0xFFFF
        out.append(left - 0x10000 if left & 0x8000 else left)
        out.append(right - 0x10000 if right & 0x8000 else right)
    return out


def swap_words(words):
    """Swap left and right."""
    return [(w << 16 | w >> 16) & 0xFFFFFFFF for w in words]


def _words_from_le16(data):
    samples = array.array("h")
    samples.frombytes(data[:len(data) & ~3])
    if sys.byteorder == "big":
        samples.byteswap()
    return samples_to_words(samples)


def words_from_raw(path):
    """A raw capture: signed 16-bit little-endian, two channels."""
    return _words_from_le16(Path(path).read_bytes())


def iter_words(path, chunk_words=1 << 20):
    """A capture (.raw or .wav) a chunk at a time, so a long run does not
    have to fit in memory."""
    path = Path(path)
    if path.suffix == ".wav":
        with wave.open(str(path), "rb") as w:
            while True:
                data = w.readframes(chunk_words)
                if not data:
                    return
                yield _words_from_le16(data)
    else:
        with open(path, "rb") as f:
            while True:
                data = f.read(chunk_words * 4)
                if not data:
                    return
                yield _words_from_le16(data)


def words_from_wav(path):
    with wave.open(str(path), "rb") as w:
        if w.getnchannels() != 2 or w.getsampwidth() != 2:
            raise ValueError(f"{path}: need 16-bit stereo, got {w.getnchannels()} "
                             f"channels of {8 * w.getsampwidth()} bits")
        return _words_from_le16(w.readframes(w.getnframes()))


@dataclass
class ChannelReport:
    exact: bool
    swapped: bool
    offset: int  # word index of the channel-test frame's sync, or -1
    reason: str


def _find_pattern(words):
    pattern = channel_pattern()
    for frame in FrameDecoder().feed(words):
        if frame.type == CHANNEL_TEST and frame.payload == pattern:
            return frame.offset
    return -1


def _find_scaled_sync(words):
    """Look for the sync word with both halves scaled by the same factor."""
    sync_l, sync_r = SYNC >> 16, SYNC & 0xFFFF
    samples = words_to_samples(words)
    for i in range(0, len(samples) - 1, 2):
        left, right = samples[i], samples[i + 1]
        if left <= 0 or right <= 0:
            continue
        fl, fr = left / sync_l, right / sync_r
        if 0.05 < fl < 0.99 and abs(fl - fr) < 0.01:
            return fl
    return None


def check_channel(words):
    """Does this capture carry the channel-test frame bit for bit?"""
    offset = _find_pattern(words)
    if offset >= 0:
        return ChannelReport(True, False, offset, "exact")
    offset = _find_pattern(swap_words(words))
    if offset >= 0:
        return ChannelReport(True, True, offset, "exact with left and right swapped")
    factor = _find_scaled_sync(words)
    if factor is not None:
        return ChannelReport(False, False, -1, f"scaled by about {factor:.3f}")
    return ChannelReport(False, False, -1,
                         "pattern not found (absent, resampled or otherwise altered)")
