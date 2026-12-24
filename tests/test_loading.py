"""Tests for track selection and loading, using a fake rekordbox database."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from djcues import db
from djcues.cli import cli


class _FakeDb:
    """Duck-typed stand-in for the rekordbox database that records ANLZ reads."""

    def __init__(self, titles, unreadable=()):
        self.anlz_reads: list[str] = []
        self.unreadable = unreadable
        self.contents = [
            SimpleNamespace(
                ID=i, Title=title, BPM=12800, Length=240, Artist=None, AnalysisDataPath=""
            )
            for i, title in enumerate(titles)
        ]

    def get_playlist(self):
        return [SimpleNamespace(ID=1, Name="Set", Attribute=0)]

    def get_playlist_songs(self, PlaylistID):
        return [SimpleNamespace(Content=c) for c in self.contents]

    def get_cue(self, ContentID):
        return []

    def get_anlz_paths(self, content):
        self.anlz_reads.append(content.Title)
        if content.Title in self.unreadable:
            raise FileNotFoundError("no analysis files")
        return {"DAT": None, "EXT": None, "2EX": None}


@pytest.fixture
def use_db(monkeypatch):
    def _use(*args, **kwargs):
        fake = _FakeDb(*args, **kwargs)
        monkeypatch.setattr(db, "_db", fake)
        return fake

    return _use


def test_load_track_reads_analysis_files_once(use_db):
    fake = use_db(["One"])
    db.load_track(fake.contents[0])
    assert fake.anlz_reads == ["One"]


def test_unreadable_analysis_files_do_not_drop_track(use_db):
    use_db(["Bad", "Good"], unreadable=["Bad"])
    tracks = db.load_playlist_tracks(1)
    assert [t.title for t in tracks] == ["Bad", "Good"]
    assert tracks[0].phrases == []
    assert tracks[0].waveform is None


@pytest.mark.parametrize("command", ["propose", "compare", "viz", "review"])
def test_only_matching_tracks_are_loaded(use_db, command):
    fake = use_db(["Miracle", "Other", None])
    # viz and review stop after loading: the fake track has no phrase data
    CliRunner().invoke(cli, [command, "Set", "mirac"])
    assert fake.anlz_reads == ["Miracle"]


def test_all_loads_every_track(use_db):
    fake = use_db(["One", "Two"])
    result = CliRunner().invoke(cli, ["compare", "Set", "--all"])
    assert result.exit_code == 0
    assert fake.anlz_reads == ["One", "Two"]


@pytest.mark.parametrize("command", ["propose", "compare", "viz", "review"])
@pytest.mark.parametrize(
    "titles, args, message",
    [
        (["One"], [], "provide a track name or use --all"),
        (["One"], ["nope"], "no track matching 'nope'"),
        ([], ["--all"], "no tracks found"),
    ],
)
def test_selection_errors_load_nothing(use_db, command, titles, args, message):
    fake = use_db(titles)
    result = CliRunner().invoke(cli, [command, "Set", *args])
    assert result.exit_code == 1
    assert message in result.output
    assert fake.anlz_reads == []
