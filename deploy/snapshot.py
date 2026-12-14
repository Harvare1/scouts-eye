"""Local recovery point before host maintenance. Run on the active server only."""
from contextlib import closing
from pathlib import Path
import os
import shutil
import sqlite3
import tempfile


def snapshot(data: Path, destination: Path) -> None:
    if data.is_symlink() or (data / "portal.sqlite3").is_symlink():
        raise ValueError("Unexpected storage link")
    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    if destination.is_symlink() or (os.name == "posix" and destination.stat().st_mode & 0o077):
        raise PermissionError("Private backup directory required")
    db = (data / "portal.sqlite3").as_uri() + "?mode=ro"
    with tempfile.TemporaryDirectory(dir=destination) as tmp:
        stage = Path(tmp) / "data"
        stage.mkdir(mode=0o700)
        with closing(sqlite3.connect(db, uri=True)) as live, closing(
            sqlite3.connect(stage / "portal.sqlite3")
        ) as copy:
            live.backup(copy)
            if copy.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("SQLite integrity check failed")
            for folder, query in [
                ("uploads", "SELECT DISTINCT uploaded_file FROM reports WHERE uploaded_file != ''"),
                ("uploads/cv", "SELECT DISTINCT cv_file FROM scout_profiles WHERE cv_file != ''"),
            ]:
                (stage / folder).mkdir(mode=0o700)
                source = data / folder
                if source.is_symlink() or source.resolve() != source:
                    raise ValueError("Unexpected storage link")
                for (name,) in copy.execute(query):
                    if name != Path(name).name or name in (".", "..") or (source / name).is_symlink():
                        raise ValueError("Unexpected file reference")
                    shutil.copyfile(source / name, stage / folder / name, follow_symlinks=False)
                    if (stage / folder / name).is_symlink():
                        raise ValueError("Unexpected file link")
        # Rotate only directories previously created by this helper.
        current = destination / "before-system"
        previous = destination / "previous"
        if current.exists():
            if previous.exists():
                if not (previous / "portal.sqlite3").is_file():
                    raise ValueError("Unexpected backup directory")
                shutil.rmtree(previous)
            current.rename(previous)
        stage.rename(current)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        snapshot(Path("/opt/andrablicken/data"), Path("/var/backups/andrablicken-maintenance"))
    except Exception:
        raise SystemExit("Local recovery copy failed. Check storage and file references on host.") from None
    print("Local recovery copy checked")
