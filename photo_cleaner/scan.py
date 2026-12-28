"""Read-only scan of a folder. Results are saved after every file."""

import io
import os
import re
import stat
import subprocess
import threading
import time
from collections.abc import Iterator

import imageio_ffmpeg
import pillow_heif
from PIL import Image, ImageOps

from . import db
from .classify import Signals, Verdict, classify_image, classify_video
from .models import Models
from .paths import DATA_DIR, QUARANTINE_NAME, THUMBS_DIR, long_path

pillow_heif.register_heif_opener()
Image.MAX_IMAGE_PIXELS = 200_000_000

IMAGE_EXT = {
    ".jpg",
    ".jpeg",
    ".jfif",
    ".png",
    ".webp",
    ".bmp",
    ".gif",
    ".tif",
    ".tiff",
    ".heic",
    ".heif",
}
VIDEO_EXT = {
    ".mp4",
    ".mov",
    ".m4v",
    ".avi",
    ".mkv",
    ".3gp",
    ".webm",
    ".wmv",
    ".mpg",
    ".mpeg",
    ".mts",
}
SKIP_DIRS = {
    "windows",
    "program files",
    "program files (x86)",
    "programdata",
    "appdata",
    "$recycle.bin",
    "system volume information",
    "node_modules",
    QUARANTINE_NAME,
}
# Cloud-only files (OneDrive and similar): reading one would download it.
CLOUD_ONLY = 0x1000 | 0x40000 | 0x400000
MIN_SIDE = 100
THUMB_SIDE = 360
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Skip(Exception):
    pass


def walk(root: str, counts: dict[str, int]) -> Iterator[tuple[str, str, os.stat_result]]:
    """Yield (path, kind, stat) without following links or entering system folders."""
    stack = [root]
    while stack:
        folder = stack.pop()
        try:
            entries = sorted(os.scandir(long_path(folder)), key=lambda e: e.name)
        except OSError:
            counts["unreadable"] += 1
            continue
        for entry in entries:
            path = os.path.join(folder, entry.name)
            try:
                if entry.is_symlink() or entry.is_junction():
                    continue
                if entry.is_dir():
                    if entry.name.lower() not in SKIP_DIRS and not entry.name.startswith("."):
                        stack.append(path)
                    continue
                ext = os.path.splitext(entry.name)[1].lower()
                kind = "image" if ext in IMAGE_EXT else "video" if ext in VIDEO_EXT else None
                if not kind or entry.name.startswith("._"):
                    continue
                # DirEntry.stat() is incomplete on Windows.
                info = os.stat(long_path(path))
            except OSError:
                counts["unreadable"] += 1
                continue
            if getattr(info, "st_file_attributes", 0) & CLOUD_ONLY:
                counts["cloud"] += 1
                continue
            if stat.S_ISREG(info.st_mode):
                yield path, kind, info


def has_camera(image: Image.Image) -> bool:
    exif = image.getexif()
    # Make and Model; the EXIF sub-block holds exposure time and aperture.
    return bool(exif.get(0x010F) or exif.get(0x0110) or exif.get_ifd(0x8769).get(0x829A))


def to_rgb(image: Image.Image) -> Image.Image:
    if image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info:
        rgba = image.convert("RGBA")
        base = Image.new("RGB", rgba.size, "white")
        base.paste(rgba, mask=rgba.getchannel("A"))
        return base
    return image.convert("RGB")


def analyse_image(path: str, models: Models | None):
    with Image.open(long_path(path)) as image:
        width, height = image.size
        if min(width, height) < MIN_SIDE:
            raise Skip
        camera, png = has_camera(image), image.format == "PNG"
        image.draft("RGB", (1280, 1280))
        image.load()
        upright = ImageOps.exif_transpose(image)
        upright.thumbnail((1280, 1280))
        view = to_rgb(upright)
    signals = Signals(
        name=os.path.basename(path),
        folder=os.path.basename(os.path.dirname(path)),
        width=width,
        height=height,
        png=png,
        camera=camera,
    )
    if models:
        signals.probs = models.classify(view)
        # The text detector is the slowest step; obvious photos do not need it.
        if signals.probs["photo"] < 0.97:
            signals.text = models.text_coverage(view)
    return classify_image(signals), view, width, height


def ffmpeg(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-nostdin", *args],
        capture_output=True,
        timeout=60,
        creationflags=NO_WINDOW,
    )


def analyse_video(path: str, models: Models | None):
    source = long_path(path)
    info = ffmpeg("-i", source).stderr.decode("utf-8", "replace")
    if "Video:" not in info:
        raise ValueError("видео не читается")
    found = re.search(r"Duration: (\d+):(\d+):([\d.]+)", info)
    seconds = 0.0
    if found:
        seconds = int(found[1]) * 3600 + int(found[2]) * 60 + float(found[3])
    frames = []
    for share in (0.1, 0.5, 0.9) if seconds > 1 else (0,):
        out = ffmpeg(
            "-ss", f"{seconds * share:.2f}", "-i", source, "-frames:v", "1",
            "-vf", "scale='min(960,iw)':-2", "-f", "image2pipe", "-c:v", "png", "-",
        ).stdout  # fmt: skip
        if out:
            frames.append(Image.open(io.BytesIO(out)).convert("RGB"))
    if not frames:
        raise ValueError("не удалось получить кадр видео")
    verdict = classify_video(
        os.path.basename(path),
        os.path.basename(os.path.dirname(path)),
        [models.classify(f) for f in frames] if models else [],
    )
    return verdict, frames[len(frames) // 2], *frames[0].size


class Scanner:
    def __init__(self, models: Models | None) -> None:
        self.models = models
        self.mode = "ai" if models else "names"
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.progress: dict = {"running": False}

    def start(self, root: str) -> None:
        with self.lock:
            if self.progress["running"]:
                raise ValueError("Проверка уже идёт")
            self.stop.clear()
            self.progress = {
                "running": True, "root": root, "phase": "list", "total": 0, "done": 0,
                "started": time.time(), "current": "", "cloud": 0, "unreadable": 0, "error": "",
            }  # fmt: skip
        threading.Thread(target=self._run, args=(root,), daemon=True).start()

    def _run(self, root: str) -> None:
        try:
            self._scan(root)
        except Exception as error:
            self.progress["error"] = f"{type(error).__name__}: {error}"
        finally:
            self.progress["running"] = False

    def _scan(self, root: str) -> None:
        progress = self.progress
        THUMBS_DIR.mkdir(parents=True, exist_ok=True)
        con = db.connect()
        # Names the file being read. Closing the window leaves it behind too, so only
        # a file that interrupted two runs in a row is given up on.
        marker = DATA_DIR / "in-progress.txt"
        attempts, _, suspect = (
            marker.read_text("utf-8").partition("\n") if marker.exists() else ("0", "", "")
        )
        try:
            files = []
            for item in walk(root, progress):
                files.append(item)
                progress["total"] = len(files)
                if self.stop.is_set():
                    return
            progress.update(phase="analyse", started=time.time())
            for path, kind, info in files:
                if self.stop.is_set():
                    return
                progress["current"] = path
                known = con.execute(
                    "SELECT size, mtime_ns, mode, state FROM files WHERE path = ?", (path,)
                ).fetchone()
                stamp = (info.st_size, info.st_mtime_ns, self.mode, "present")
                if not known or tuple(known) != stamp:
                    tried = int(attempts or 0) if path == suspect else 0
                    marker.write_text(f"{tried + 1}\n{path}", "utf-8", errors="replace")
                    self._one(con, root, path, kind, info, tried >= 2)
                progress["done"] += 1
            # Files deleted or renamed outside the app since the last scan.
            present = {path for path, _, _ in files}
            for row in con.execute("SELECT id, path FROM files WHERE state = 'present'").fetchall():
                inside = row["path"].startswith(os.path.join(root, ""))
                if (
                    inside
                    and row["path"] not in present
                    and not os.path.exists(long_path(row["path"]))
                ):
                    con.execute("UPDATE files SET state = 'missing' WHERE id = ?", (row["id"],))
        finally:
            marker.unlink(missing_ok=True)
            con.close()

    def _one(self, con, root, path, kind, info, crashed: bool) -> None:
        view, width, height = None, None, None
        try:
            if crashed:
                raise ValueError("файл дважды прервал проверку")
            analyse = analyse_image if kind == "image" else analyse_video
            verdict, view, width, height = analyse(path, self.models)
        except Skip:
            return
        except Exception as error:
            verdict = Verdict("error", False, 0, f"не открывается: {error}"[:200])
        file_id = con.execute(
            """INSERT INTO files
                 (path, root, kind, size, mtime_ns, mode, grp, checked, score, reason, width, height)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT (path) DO UPDATE SET
                 root = excluded.root, kind = excluded.kind, size = excluded.size,
                 mtime_ns = excluded.mtime_ns, mode = excluded.mode, grp = excluded.grp,
                 checked = excluded.checked, score = excluded.score, reason = excluded.reason,
                 width = excluded.width, height = excluded.height, state = 'present'
               RETURNING id""",
            (path, root, kind, info.st_size, info.st_mtime_ns, self.mode, verdict.group,
             verdict.checked, verdict.score, verdict.reason, width, height),
        ).fetchone()[0]  # fmt: skip
        # Ordinary photos are never listed, so they need no thumbnail.
        if view and verdict.group != "photo":
            view.thumbnail((THUMB_SIDE, THUMB_SIDE))
            view.save(THUMBS_DIR / f"{file_id}.jpg", quality=80)
