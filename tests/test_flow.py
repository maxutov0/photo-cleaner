import os

import pytest

from photo_cleaner import mover
from photo_cleaner.paths import QUARANTINE_NAME
from photo_cleaner.scan import Scanner


def run_scan(root):
    scanner = Scanner(None)
    scanner.progress = {"running": True, "total": 0, "done": 0, "cloud": 0, "unreadable": 0}
    scanner._scan(str(root))
    return scanner


def groups(con):
    rows = con.execute("SELECT path, grp FROM files WHERE state = 'present'")
    return {os.path.basename(r["path"]): r["grp"] for r in rows}


def tree(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_scan_move_undo(library, con):
    before = tree(library)
    run_scan(library)
    assert groups(con) == {
        "Снимок экрана 1.png": "screenshot",
        "Screenshot_2.png": "screenshot",
        "IMG_0001.jpg": "photo",
        "broken.jpg": "error",
    }
    assert tree(library) == before

    assert mover.move_checked(con, "screenshot")["moved"] == 2
    assert (library / QUARANTINE_NAME / "Лето 2016" / "Screenshot_2.png").exists()
    assert not (library / "Лето 2016" / "Screenshot_2.png").exists()
    run_scan(library)
    assert "Screenshot_2.png" not in groups(con)

    batch = mover.batches(con)[0]["batch"]
    assert mover.undo(con, batch) == {"restored": 2, "failed": []}
    assert tree(library) == before
    assert groups(con)["Screenshot_2.png"] == "screenshot"


def test_never_overwrites(library, con):
    run_scan(library)
    taken = library / QUARANTINE_NAME / "Снимок экрана 1.png"
    taken.parent.mkdir()
    taken.write_bytes(b"older")
    mover.move_checked(con, "screenshot")
    assert taken.read_bytes() == b"older"
    assert (taken.parent / "Снимок экрана 1 (1).png").exists()

    original = library / "Снимок экрана 1.png"
    original.write_bytes(b"new file")
    result = mover.undo(con, 1)
    assert (result["restored"], len(result["failed"])) == (1, 1)
    assert original.read_bytes() == b"new file"
    assert mover.batches(con)[0]["files"] == 1


def test_changed_file_stays(library, con):
    run_scan(library)
    changed = library / "Снимок экрана 1.png"
    changed.write_bytes(b"changed")
    result = mover.move_checked(con, "screenshot")
    assert (result["moved"], len(result["failed"])) == (1, 1)
    assert changed.exists()


@pytest.mark.parametrize("renamed", [True, False])
def test_recovers_interrupted_move(library, con, renamed):
    run_scan(library)
    row = con.execute("SELECT * FROM files WHERE path LIKE '%Screenshot_2.png'").fetchone()
    dst = str(library / QUARANTINE_NAME / "Screenshot_2.png")
    con.execute(
        "INSERT INTO moves (batch, file_id, src, dst, state) VALUES (1, ?, ?, ?, 'planned')",
        (row["id"], row["path"], dst),
    )
    if renamed:
        mover.rename(row["path"], dst)
    mover.recover(con)
    assert len(mover.batches(con)) == int(renamed)
    assert ("Screenshot_2.png" in groups(con)) is not renamed


@pytest.mark.parametrize(("attempts", "group"), [(1, "photo"), (2, "error")])
def test_file_is_given_up_after_two_interruptions(library, con, data_dir, attempts, group):
    path = library / "IMG_0001.jpg"
    (data_dir / "in-progress.txt").write_text(f"{attempts}\n{path}", "utf-8")
    run_scan(library)
    assert groups(con)["IMG_0001.jpg"] == group


def test_long_paths(tmp_path, con):
    from PIL import Image

    from photo_cleaner.paths import long_path

    root = tmp_path / "long"
    deep = os.path.join(root, *["очень длинное имя папки" * 2] * 6)
    os.makedirs(long_path(deep))
    path = os.path.join(deep, "Screenshot_1.png")
    Image.new("RGB", (400, 300)).save(long_path(path))
    run_scan(root)
    assert groups(con) == {"Screenshot_1.png": "screenshot"}
    assert mover.move_checked(con, "screenshot")["moved"] == 1
    assert mover.undo(con, 1)["restored"] == 1
    assert mover.exists(path)
