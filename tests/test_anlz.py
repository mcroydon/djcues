"""Tests for the ANLZ section reader, checked against pyrekordbox's parser."""

from __future__ import annotations

import random
import struct

import pytest
from pyrekordbox.anlz import AnlzFile

from djcues import anlz


def _section(name: bytes, header_len: int, body: bytes) -> bytes:
    return struct.pack(">4sII", name, header_len, 12 + len(body)) + body


def _pqtz(times):
    beats = b"".join(struct.pack(">HHI", i % 4 + 1, 12800, t) for i, t in enumerate(times))
    return _section(b"PQTZ", 24, struct.pack(">4xII", 0x80000, len(times)) + beats)


def _pwv5(entries):
    header = struct.pack(">III", 2, len(entries), 0)
    return _section(b"PWV5", 24, header + struct.pack(f">{len(entries)}H", *entries))


def _pssi(mood, end_beat, phrases):
    entries = b"".join(
        struct.pack(">HHH18x", i, beat, kind) for i, (beat, kind) in enumerate(phrases, 1)
    )
    header = struct.pack(">IHH6xH2xBx", 24, len(phrases), mood, end_beat, 0)
    return _section(b"PSSI", 32, header + entries)


def _write(path, *sections):
    body = b"".join(sections)
    path.write_bytes(struct.pack(">4sII16x", b"PMAI", 28, 28 + len(body)) + body)
    return path


def test_read_sections_returns_only_wanted(tmp_path):
    pqtz, pwv5 = _pqtz([77]), _pwv5([1, 2])
    path = _write(tmp_path / "ANLZ0000.EXT", _section(b"XXXX", 12, b"junk"), pqtz, pwv5)
    assert anlz.read_sections(path, {"PWV5", "PSSI"}) == {"PWV5": pwv5}


@pytest.mark.parametrize("tag_len", [0, 10_000])
def test_read_sections_rejects_bad_lengths(tmp_path, tag_len):
    path = _write(tmp_path / "ANLZ0000.EXT", struct.pack(">4sII", b"XXXX", 12, tag_len))
    with pytest.raises(ValueError, match="invalid length"):
        anlz.read_sections(path, {"PSSI"})


def test_read_sections_rejects_other_files(tmp_path):
    path = tmp_path / "ANLZ0000.DAT"
    path.write_bytes(b"not an analysis file")
    with pytest.raises(ValueError, match="not an ANLZ file"):
        anlz.read_sections(path, {"PQTZ"})


def test_first_beat():
    assert anlz.first_beat_ms(_pqtz([77, 546])) == 77.0
    assert anlz.first_beat_ms(_pqtz([])) is None


def test_song_structure():
    content = anlz.song_structure(_pssi(1, 65, [(1, 1), (33, 5)]))
    assert (content.mood, content.end_beat) == (1, 65)
    assert [(e.beat, e.kind) for e in content.entries] == [(1, 1), (33, 5)]


@pytest.mark.parametrize("count", [0, 1, 799, 800, 5003])
def test_color_waveform_matches_pyrekordbox(tmp_path, count):
    rng = random.Random(count)
    pwv5 = _pwv5([rng.randrange(0x10000) for _ in range(count)])
    path = _write(tmp_path / "ANLZ0000.EXT", pwv5)
    heights, colors = AnlzFile.parse_file(path).get_tag("PWV5").get()

    step = max(1, count // 800)
    peaks = [
        max(range(i, min(i + step, count)), key=lambda j: heights[j])
        for i in range(0, count, step)
    ]
    points = anlz.color_waveform(pwv5, 800)
    assert [(p.height, p.red, p.green, p.blue) for p in points] == [
        (heights[j], *colors[j]) for j in peaks
    ]


def test_color_waveform_rejects_truncated_data():
    with pytest.raises(ValueError, match="PWV5"):
        anlz.color_waveform(_pwv5([1, 2, 3])[:-2], 800)
