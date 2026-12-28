"""Review page and JSON API, reachable only from this computer."""

import io
import json
import os
import secrets
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from PIL import Image, ImageOps

from . import db, mover
from .classify import GROUPS
from .paths import APP_DIR, THUMBS_DIR, long_path
from .scan import NO_WINDOW, Scanner, to_rgb

PAGE = Path(__file__).with_name("web") / "index.html"
PAGE_SIZE = 120
LISTED = tuple(g for g in GROUPS if g not in ("photo", "error"))

PICK_FOLDER = """
import sys, tkinter
from tkinter import filedialog
root = tkinter.Tk(); root.withdraw(); root.attributes("-topmost", True)
sys.stdout.buffer.write(filedialog.askdirectory(parent=root).encode("utf-8"))
"""


class App:
    def __init__(self, scanner: Scanner) -> None:
        self.scanner = scanner
        self.token = secrets.token_urlsafe(24)
        self.files_lock = threading.Lock()

    # --- reading -----------------------------------------------------------

    def state(self, con) -> dict:
        groups = {g: {"files": 0, "size": 0, "checked": 0, "checked_size": 0} for g in GROUPS}
        for row in con.execute(
            """SELECT grp, COUNT(*) AS files, SUM(size) AS size, SUM(checked) AS checked,
                      SUM(size * checked) AS checked_size
               FROM files WHERE state = 'present' GROUP BY grp"""
        ):
            groups[row["grp"]] = {k: row[k] for k in ("files", "size", "checked", "checked_size")}
        home = Path.home()
        folders = [home / n for n in ("Pictures", "Videos", "Desktop", "Downloads")]
        return {
            "scan": self.scanner.progress,
            "mode": self.scanner.mode,
            "groups": groups,
            "batches": mover.batches(con),
            "folders": [str(f) for f in folders if f.is_dir()],
        }

    def files(self, con, group: str, page: int) -> dict:
        rows = con.execute(
            """SELECT id, path, kind, size, checked, reason, width, height FROM files
               WHERE state = 'present' AND grp = ? ORDER BY score DESC, id LIMIT ? OFFSET ?""",
            (group, PAGE_SIZE, page * PAGE_SIZE),
        ).fetchall()
        return {"files": [dict(r) for r in rows], "page_size": PAGE_SIZE}

    def path_of(self, con, file_id: int) -> tuple[str, str]:
        row = con.execute(
            "SELECT path, kind FROM files WHERE id = ? AND state = 'present'", (file_id,)
        ).fetchone()
        if not row:
            raise LookupError("Файл не найден")
        return row["path"], row["kind"]

    def full_image(self, con, file_id: int) -> bytes:
        path, kind = self.path_of(con, file_id)
        if kind == "video":
            return (THUMBS_DIR / f"{file_id}.jpg").read_bytes()
        with Image.open(long_path(path)) as image:
            image.draft("RGB", (1800, 1800))
            view = ImageOps.exif_transpose(image)
            view.thumbnail((1800, 1800))
            out = io.BytesIO()
            to_rgb(view).save(out, "JPEG", quality=88)
        return out.getvalue()

    # --- actions -----------------------------------------------------------

    def action(self, con, name: str, body: dict) -> dict:
        if name == "scan":
            root = os.path.abspath(str(body.get("path", "")).strip().strip('"'))
            if not body.get("path") or not os.path.isdir(root):
                raise ValueError("Такой папки нет")
            with self.files_lock:
                self.scanner.start(root)
        elif name == "stop":
            self.scanner.stop.set()
        elif name == "check":
            con.executemany(
                "UPDATE files SET checked = ? WHERE id = ?",
                [(bool(body["checked"]), int(i)) for i in body["ids"]],
            )
        elif name == "check-group":
            con.execute(
                "UPDATE files SET checked = ? WHERE state = 'present' AND grp = ?",
                (bool(body["checked"]), self.listed(body)),
            )
        elif name in ("move", "undo"):
            with self.files_lock:
                if self.scanner.progress["running"]:
                    raise ValueError("Сначала дождись конца проверки или останови её")
                if name == "move":
                    return mover.move_checked(con, self.listed(body))
                return mover.undo(con, int(body["batch"]))
        elif name == "open":
            open_file(self.path_of(con, int(body["id"]))[0])
        elif name == "pick":
            return {"path": pick_folder()}
        else:
            raise LookupError(name)
        return {}

    @staticmethod
    def listed(body: dict) -> str:
        if body["group"] not in LISTED:
            raise ValueError("Неизвестная группа")
        return body["group"]


def pick_folder() -> str:
    result = subprocess.run(
        [sys.executable, "-c", PICK_FOLDER], cwd=APP_DIR, capture_output=True,
        creationflags=NO_WINDOW,
    )  # fmt: skip
    if result.returncode:
        raise ValueError("Окно выбора не открылось, вставь путь вручную")
    path = result.stdout.decode("utf-8")
    return os.path.normpath(path) if path else ""


def open_file(path: str) -> None:
    if sys.platform == "win32":
        os.startfile(path)
    else:
        subprocess.Popen(["open", path])


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:
            pass

        def reply(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def json(self, value: dict, status: int = 200) -> None:
            self.reply(status, json.dumps(value).encode(), "application/json")

        def handle_request(self, handler) -> None:
            # Other sites must not reach this server through a rebound DNS name.
            port = self.server.server_address[1]
            if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
                self.json({"error": "forbidden"}, 403)
                return
            con = db.connect()
            try:
                handler(con)
            except (BrokenPipeError, ConnectionError):
                pass
            except LookupError as error:
                self.json({"error": str(error)}, 404)
            except (ValueError, OSError) as error:
                self.json({"error": str(error)}, 400)
            finally:
                con.close()

        def do_GET(self) -> None:
            self.handle_request(self.get)

        def do_POST(self) -> None:
            self.handle_request(self.post)

        def get(self, con) -> None:
            url = urlparse(self.path)
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            if url.path == "/":
                html = PAGE.read_text("utf-8").replace("__TOKEN__", app.token)
                self.reply(200, html.encode(), "text/html; charset=utf-8")
            elif url.path == "/api/state":
                self.json(app.state(con))
            elif url.path == "/api/files":
                self.json(app.files(con, query["group"], int(query.get("page", 0))))
            elif url.path.startswith("/thumb/"):
                file_id = int(url.path.removeprefix("/thumb/"))
                self.reply(200, (THUMBS_DIR / f"{file_id}.jpg").read_bytes(), "image/jpeg")
            elif url.path.startswith("/full/"):
                image = app.full_image(con, int(url.path.removeprefix("/full/")))
                self.reply(200, image, "image/jpeg")
            else:
                self.json({"error": "not found"}, 404)

        def post(self, con) -> None:
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            if not secrets.compare_digest(self.headers.get("X-Token", ""), app.token):
                self.json({"error": "Обнови страницу"}, 403)
                return
            name = urlparse(self.path).path.removeprefix("/api/")
            self.json(app.action(con, name, json.loads(body or b"{}")))

    return Handler


def serve(app: App, port: int) -> ThreadingHTTPServer:
    class Server(ThreadingHTTPServer):
        daemon_threads = True
        # On Windows address reuse would let a second copy share the port.
        allow_reuse_address = sys.platform != "win32"

    return Server(("127.0.0.1", port), make_handler(app))
