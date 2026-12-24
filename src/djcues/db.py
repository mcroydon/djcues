"""Read tracks, cues, and phrase data from the rekordbox database."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Any

from pyrekordbox import Rekordbox6Database

from djcues import anlz
from djcues.constants import resolve_phrase_label
from djcues.models import BeatGrid, CuePoint, Phrase, Track, WaveformPoint

logger = logging.getLogger(__name__)

_db: Rekordbox6Database | None = None


def get_db() -> Rekordbox6Database:
    """Get or create the shared database connection."""
    global _db
    if _db is None:
        _db = Rekordbox6Database()
    return _db


def find_playlist(name: str) -> Any | None:
    """Find a playlist by exact name. Returns the pyrekordbox playlist object or None.

    Prefers actual playlists over folders when names collide.
    Attribute: 0 or -128 = playlist, 1 = folder.
    """
    db = get_db()
    folder_match = None
    for pl in db.get_playlist():
        if pl.Name == name:
            if pl.Attribute != 1:
                return pl  # actual playlist — return immediately
            folder_match = pl  # folder — keep as fallback
    return folder_match


def _read_anlz_sections(track_content: Any) -> dict[str, bytes]:
    """Read the ANLZ sections djcues uses, leaving out any that can't be read."""
    sections: dict[str, bytes] = {}
    try:
        paths = get_db().get_anlz_paths(track_content)
    except Exception as e:
        logger.warning("Could not find analysis files for %s: %s", track_content.Title, e)
        return sections

    for file_type, wanted in (("DAT", {"PQTZ"}), ("EXT", {"PSSI", "PWV5"})):
        path = paths.get(file_type)
        if path is None:
            continue
        try:
            sections.update(anlz.read_sections(path, wanted))
        except Exception as e:
            logger.warning("Could not read %s for %s: %s", path.name, track_content.Title, e)
    return sections


def _extract_beat_grid(track_content: Any, sections: dict[str, bytes]) -> BeatGrid:
    """Extract BPM and first beat position from a track's analysis data."""
    bpm = track_content.BPM / 100

    # Try to get first beat from ANLZ beat grid
    first_beat_ms = 0.0
    try:
        if "PQTZ" in sections:
            first_beat_ms = anlz.first_beat_ms(sections["PQTZ"]) or 0.0
    except Exception as e:
        logger.warning("Could not read beat grid for %s: %s", track_content.Title, e)

    return BeatGrid(first_beat_ms=first_beat_ms, bpm=bpm)


def _extract_phrases(
    track_content: Any, sections: dict[str, bytes], beat_grid: BeatGrid
) -> list[Phrase]:
    """Extract PSSI phrase structure from a track's analysis data."""
    phrases: list[Phrase] = []
    if "PSSI" not in sections:
        return phrases

    try:
        content = anlz.song_structure(sections["PSSI"])
        entries = list(content.entries)

        for i, entry in enumerate(entries):
            next_beat = entries[i + 1].beat if i + 1 < len(entries) else content.end_beat
            pos_ms = beat_grid.beat_to_ms(entry.beat)
            end_ms = beat_grid.beat_to_ms(next_beat)

            phrases.append(Phrase(
                beat_start=entry.beat,
                beat_end=next_beat,
                kind=entry.kind,
                label=resolve_phrase_label(content.mood, entry.kind),
                position_ms=pos_ms,
                duration_ms=end_ms - pos_ms,
            ))
    except Exception as e:
        logger.warning("Could not read phrases for %s: %s", track_content.Title, e)

    return phrases


def _extract_cues(track_content: Any) -> list[CuePoint]:
    """Extract cue points from the database."""
    db = get_db()
    cues: list[CuePoint] = []

    for c in db.get_cue(ContentID=track_content.ID):
        loop_end = None
        if c.OutMsec is not None and c.OutMsec > 0:
            loop_end = float(c.OutMsec)

        cues.append(CuePoint(
            kind=c.Kind,
            position_ms=float(c.InMsec),
            loop_end_ms=loop_end,
            color_table_index=c.ColorTableIndex,
            color=c.Color if c.Color is not None else -1,
            comment=c.Comment or "",
        ))

    return cues


def _extract_waveform(
    track_content: Any, sections: dict[str, bytes], max_points: int = 800
) -> list[WaveformPoint] | None:
    """Extract color waveform from PWV5 data, downsampled for display."""
    if "PWV5" not in sections:
        return None
    try:
        return anlz.color_waveform(sections["PWV5"], max_points)
    except Exception as e:
        logger.warning("Could not read waveform for %s: %s", track_content.Title, e)
    return None


def _extract_vocal_track(track_content: Any) -> list[int] | None:
    """Extract PVDI vocal detection data from the .2EX ANLZ file.

    Returns a list of per-frame vocal confidence values (0-4),
    where each frame covers 1024/22050 ≈ 46.4ms.
    """
    import struct
    anlz_rel = track_content.AnalysisDataPath
    if not anlz_rel:
        return None
    base = __import__("pathlib").Path.home() / "Library/Pioneer/rekordbox/share"
    ex2_path = base / anlz_rel.lstrip("/").replace("ANLZ0000.DAT", "ANLZ0000.2EX")
    if not ex2_path.exists():
        return None
    try:
        with open(ex2_path, "rb") as f:
            data = f.read()
        pos = data.find(b"PVDI")
        if pos < 0:
            return None
        header_len = struct.unpack(">I", data[pos + 4 : pos + 8])[0]
        tag_len = struct.unpack(">I", data[pos + 8 : pos + 12])[0]
        body = data[pos + header_len : pos + tag_len]
        return list(body)
    except Exception as e:
        logger.warning("Could not read vocal track for %s: %s", track_content.Title, e)
        return None


def load_track(track_content: Any) -> Track:
    """Load a single track with all analysis data."""
    sections = _read_anlz_sections(track_content)
    beat_grid = _extract_beat_grid(track_content, sections)
    phrases = _extract_phrases(track_content, sections, beat_grid)
    cues = _extract_cues(track_content)
    waveform = _extract_waveform(track_content, sections)
    vocal_track = _extract_vocal_track(track_content)

    artist_name = ""
    if track_content.Artist:
        artist_name = track_content.Artist.Name or ""

    return Track(
        id=track_content.ID,
        title=track_content.Title or "",
        artist=artist_name,
        bpm=track_content.BPM / 100,
        duration_ms=float(track_content.Length or 0) * 1000,
        analysis_path=track_content.AnalysisDataPath or "",
        cues=cues,
        phrases=phrases,
        beat_grid=beat_grid,
        waveform=waveform,
        vocal_track=vocal_track,
    )


def get_playlist_contents(playlist_id: int) -> list[Any]:
    """Get the database entries for a playlist's tracks, without analysis data."""
    songs = get_db().get_playlist_songs(PlaylistID=playlist_id)
    return [song.Content for song in songs if song.Content is not None]


def load_tracks(contents: Iterable[Any]) -> list[Track]:
    """Load full analysis data for the given tracks, skipping any that fail."""
    tracks: list[Track] = []
    for content in contents:
        try:
            tracks.append(load_track(content))
        except Exception as e:
            logger.warning("Skipping track %s: %s", content.Title, e)
    return tracks


def load_playlist_tracks(playlist_id: int) -> list[Track]:
    """Load all tracks from a playlist with full analysis data."""
    return load_tracks(get_playlist_contents(playlist_id))
