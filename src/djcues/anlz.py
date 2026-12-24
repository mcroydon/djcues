"""Fast reader for the few ANLZ sections djcues needs.

pyrekordbox decodes every section of an analysis file, one value at a time.
Most of that is waveform data djcues doesn't use, and it dominates loading
time. This module picks out single sections and decodes the large ones with
bulk byte operations.

Format reference: https://pyrekordbox.readthedocs.io/en/latest/formats/anlz.html
"""

from __future__ import annotations

import pathlib
import struct
from typing import Any

from pyrekordbox.anlz import AnlzFile

from djcues.models import WaveformPoint

# Extracts the 5-bit height from the low byte of a PWV5 entry
_PWV5_HEIGHT = bytes((b & 0x7C) >> 2 for b in range(256))


def read_sections(path: pathlib.Path, wanted: set[str]) -> dict[str, bytes]:
    """Return the first section of each wanted type, including its header."""
    data = path.read_bytes()
    magic, pos, file_len = struct.unpack_from(">4sII", data)
    if magic != b"PMAI":
        raise ValueError(f"{path.name} is not an ANLZ file")

    sections: dict[str, bytes] = {}
    while pos < file_len and len(sections) < len(wanted):
        tag, _, tag_len = struct.unpack_from(">4sII", data, pos)
        if tag_len < 12 or pos + tag_len > len(data):
            raise ValueError(f"{path.name} has a section with an invalid length")
        name = tag.decode("ascii", "replace")
        if name in wanted and name not in sections:
            sections[name] = data[pos : pos + tag_len]
        pos += tag_len
    return sections


def first_beat_ms(pqtz: bytes) -> float | None:
    """Get the time of the first beat from a PQTZ (beat grid) section."""
    (count,) = struct.unpack_from(">I", pqtz, 20)
    if count == 0:
        return None
    _beat, _tempo, time_ms = struct.unpack_from(">HHI", pqtz, 24)
    return float(time_ms)


def song_structure(pssi: bytes) -> Any:
    """Decode a PSSI (phrase) section.

    The section can be XOR-masked, so leave decoding to pyrekordbox by wrapping
    the section in a minimal ANLZ file.
    """
    header = struct.pack(">4sII16x", b"PMAI", 28, 28 + len(pssi))
    return AnlzFile.parse(header + pssi).get_tag("PSSI").content


def color_waveform(pwv5: bytes, max_points: int) -> list[WaveformPoint]:
    """Decode a PWV5 (color detail waveform) section, downsampled for display.

    Each entry is 16 bits: red (3), green (3), blue (3), height (5), unused (2).
    """
    entry_size, count = struct.unpack_from(">II", pwv5, 12)
    entries = pwv5[24 : 24 + count * 2]
    if entry_size != 2 or len(entries) != count * 2:
        raise ValueError("unexpected PWV5 layout")

    heights = entries[1::2].translate(_PWV5_HEIGHT)
    step = max(1, count // max_points)
    points: list[WaveformPoint] = []
    for start in range(0, count, step):
        # Take max height in each chunk for peak representation
        chunk = heights[start : start + step]
        height = max(chunk)
        (entry,) = struct.unpack_from(">H", entries, (start + chunk.index(height)) * 2)
        # Same color scaling as pyrekordbox's PWV5AnlzTag.get()
        points.append(WaveformPoint(
            height=height / 31,
            red=(entry & 0xE000) >> 12,
            green=(entry & 0x1C00) >> 10,
            blue=(entry & 0x0380) >> 7,
        ))
    return points
