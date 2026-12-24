"""Tracks that rekordbox hasn't analyzed must not abort a whole playlist."""

from __future__ import annotations

from types import SimpleNamespace

from click.testing import CliRunner

from djcues import db
from djcues.cli import cli


def _content(id_, title, bpm):
    return SimpleNamespace(
        ID=id_, Title=title, BPM=bpm, Length=240, Artist=None, AnalysisDataPath=""
    )


def test_propose_all_skips_tracks_without_bpm(monkeypatch, caplog):
    contents = [_content(1, "Unanalyzed", 0), _content(2, "Analyzed", 12800)]
    fake_db = SimpleNamespace(
        get_playlist=lambda: [SimpleNamespace(ID=1, Name="Set", Attribute=0)],
        get_playlist_songs=lambda PlaylistID: [SimpleNamespace(Content=c) for c in contents],
        get_cue=lambda ContentID: [],
        get_anlz_paths=lambda content: {"DAT": None, "EXT": None, "2EX": None},
        read_anlz_files=lambda content: {},
    )
    monkeypatch.setattr(db, "_db", fake_db)

    result = CliRunner().invoke(cli, ["propose", "Set", "--all"])

    assert result.exit_code == 0
    assert "Analyzed" in result.output
    assert "Skipping track Unanalyzed: track has no BPM" in caplog.text
