"""Move reviewed files to a folder on the same drive, and move them back."""

import os

from .paths import QUARANTINE_NAME, long_path


def exists(path: str) -> bool:
    return os.path.lexists(long_path(path))


def rename(src: str, dst: str) -> None:
    if exists(dst):
        raise FileExistsError(f"уже существует: {dst}")
    os.makedirs(long_path(os.path.dirname(dst)), exist_ok=True)
    os.rename(long_path(src), long_path(dst))


def free_name(path: str) -> str:
    stem, ext = os.path.splitext(path)
    candidate, number = path, 1
    while exists(candidate):
        candidate = f"{stem} ({number}){ext}"
        number += 1
    return candidate


def recover(con) -> None:
    """Settle journal rows left by an interrupted run."""
    for row in con.execute("SELECT * FROM moves WHERE state IN ('planned', 'undoing')").fetchall():
        moved = exists(row["dst"]) and not exists(row["src"])
        if row["state"] == "planned":
            finish(con, row["id"], row["file_id"], "done" if moved else "failed")
        else:
            finish(con, row["id"], row["file_id"], "done" if moved else "undone")


def finish(con, move_id: int, file_id: int, state: str) -> None:
    con.execute("BEGIN")
    con.execute("UPDATE moves SET state = ? WHERE id = ?", (state, move_id))
    con.execute(
        "UPDATE files SET state = ? WHERE id = ?",
        ("moved" if state == "done" else "present", file_id),
    )
    con.execute("COMMIT")


def move_checked(con, group: str) -> dict:
    rows = con.execute(
        "SELECT * FROM files WHERE state = 'present' AND checked = 1 AND grp = ?", (group,)
    ).fetchall()
    batch = con.execute("SELECT COALESCE(MAX(batch), 0) + 1 FROM moves").fetchone()[0]
    moved, size, failed = 0, 0, []
    for row in rows:
        src = row["path"]
        try:
            info = os.stat(long_path(src))
        except OSError as error:
            failed.append(f"{src}: {error.strerror}")
            continue
        if (info.st_size, info.st_mtime_ns) != (row["size"], row["mtime_ns"]):
            failed.append(f"{src}: файл изменился после проверки")
            continue
        relative = os.path.relpath(src, row["root"])
        dst = free_name(os.path.join(row["root"], QUARANTINE_NAME, relative))
        move_id = con.execute(
            "INSERT INTO moves (batch, file_id, src, dst, state) VALUES (?, ?, ?, ?, 'planned')",
            (batch, row["id"], src, dst),
        ).lastrowid
        try:
            rename(src, dst)
        except OSError as error:
            finish(con, move_id, row["id"], "failed")
            failed.append(f"{src}: {error.strerror or error}")
            continue
        finish(con, move_id, row["id"], "done")
        moved += 1
        size += row["size"]
    return {"moved": moved, "size": size, "failed": failed}


def undo(con, batch: int) -> dict:
    rows = con.execute(
        "SELECT * FROM moves WHERE batch = ? AND state = 'done' ORDER BY id DESC", (batch,)
    ).fetchall()
    restored, failed = 0, []
    for row in rows:
        if not exists(row["dst"]):
            failed.append(f"{row['dst']}: файла уже нет")
            continue
        con.execute("UPDATE moves SET state = 'undoing' WHERE id = ?", (row["id"],))
        try:
            rename(row["dst"], row["src"])
        except OSError as error:
            con.execute("UPDATE moves SET state = 'done' WHERE id = ?", (row["id"],))
            failed.append(f"{row['src']}: {error.strerror or error}")
            continue
        finish(con, row["id"], row["file_id"], "undone")
        restored += 1
    return {"restored": restored, "failed": failed}


def batches(con) -> list[dict]:
    rows = con.execute(
        """SELECT m.batch, COUNT(*) AS files, SUM(f.size) AS size, MIN(m.created_at) AS created_at,
                  MIN(f.root) AS root
           FROM moves m JOIN files f ON f.id = m.file_id
           WHERE m.state = 'done' GROUP BY m.batch ORDER BY m.batch DESC"""
    ).fetchall()
    return [{**dict(r), "folder": os.path.join(r["root"], QUARANTINE_NAME)} for r in rows]
