import sqlite3
from contextlib import closing

import pytest

from deploy.snapshot import before_multiscout, snapshot


def test_snapshot_includes_wal_and_files_and_preserves_previous_copy(tmp_path):
    data = tmp_path / "live"
    backups = tmp_path / "private"
    (data / "uploads/cv").mkdir(parents=True)
    (data / "uploads/cv/a.pdf").write_bytes(b"cv")
    (data / "uploads/b.pdf").write_bytes(b"report")
    with closing(sqlite3.connect(data / "portal.sqlite3")) as db:
        db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE reports(uploaded_file TEXT);
            CREATE TABLE scout_profiles(cv_file TEXT);
            INSERT INTO reports VALUES ('b.pdf'), (NULL);
            INSERT INTO scout_profiles VALUES ('a.pdf');
        """)
        snapshot(data, backups)
        copy = backups / "before-system"
        with closing(sqlite3.connect(copy / "portal.sqlite3")) as restored:
            assert restored.execute("SELECT cv_file FROM scout_profiles").fetchone() == ("a.pdf",)
        assert (copy / "uploads/cv/a.pdf").read_bytes() == b"cv"
        assert (copy / "uploads/b.pdf").read_bytes() == b"report"
        db.executescript("UPDATE reports SET uploaded_file='../x';")
        with pytest.raises(ValueError):
            snapshot(data, backups)
        assert (copy / "uploads/b.pdf").read_bytes() == b"report"


def test_multiscout_backup_is_only_taken_before_migration(tmp_path):
    data = tmp_path / "live"
    data.mkdir()
    backups = tmp_path / "private"
    with closing(sqlite3.connect(data / "portal.sqlite3")) as db:
        db.executescript("""
            CREATE TABLE reports(uploaded_file TEXT);
            CREATE TABLE scout_profiles(cv_file TEXT);
        """)
        before_multiscout(data, backups)
        assert (backups / "before-system/portal.sqlite3").is_file()
        db.execute("CREATE TABLE additional_scouts(assignment_id INTEGER,scout_id INTEGER)")
        db.execute("CREATE TABLE assignments(id INTEGER,scout_id INTEGER)")
        before_multiscout(data, backups)
        assert (backups / "previous/portal.sqlite3").is_file()
        db.execute("ALTER TABLE assignments ADD COLUMN applications_paused INTEGER NOT NULL DEFAULT 0")
        before_multiscout(data, backups)
        with closing(sqlite3.connect(backups / "before-system/portal.sqlite3")) as copy:
            assert [row[1] for row in copy.execute("PRAGMA table_info(assignments)")] == ["id","scout_id"]
