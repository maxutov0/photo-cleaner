"""Drive the real program over HTTP: scan, move, undo.

python tests/e2e.py <command that starts the program>
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

import imageio_ffmpeg
import pillow_heif
from PIL import Image, ImageDraw

pillow_heif.register_heif_opener()
PORT = 8799
BASE = f"http://127.0.0.1:{PORT}"


def call(path: str, body: dict | None = None, token: str = "") -> bytes:
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(BASE + path, data, {"X-Token": token})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


def make_library(root: Path) -> None:
    folder = root / "Лето 2016"
    folder.mkdir(parents=True)
    text = Image.new("RGB", (1000, 700), "white")
    draw = ImageDraw.Draw(text)
    for line in range(9):
        draw.text(
            (60, 50 + line * 68), "Meeting notes: buy milk and call home", "black", font_size=42
        )
    text.save(folder / "заметка.jpg")
    Image.effect_noise((800, 600), 60).convert("RGB").save(folder / "Снимок экрана 1.png")
    Image.effect_noise((800, 600), 60).convert("RGB").save(folder / "photo.heic")
    (folder / "broken.jpg").write_bytes(b"broken")
    subprocess.run(
        [imageio_ffmpeg.get_ffmpeg_exe(), "-loglevel", "error", "-f", "lavfi", "-i",
         "testsrc=duration=2:size=640x360:rate=10", str(folder / "Запись экрана 1.mp4")],
        check=True,
    )  # fmt: skip


def tree(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def wait_for_server(process: subprocess.Popen) -> str:
    for _ in range(600):
        if process.poll() is not None:
            sys.exit(f"The program stopped with code {process.returncode}")
        try:
            return re.search(r'TOKEN = "([^"]+)"', call("/").decode())[1]
        except (urllib.error.URLError, ConnectionError):
            time.sleep(1)
    sys.exit("The program did not start")


def main() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        root = Path(temp) / "Мои фото"
        make_library(root)
        before = tree(root)
        env = {**os.environ, "PHOTO_CLEANER_DATA": str(Path(temp) / "data")}
        command = [*sys.argv[1:], "--no-browser", "--require-models", "--port", str(PORT)]
        process = subprocess.Popen(command, env=env)
        try:
            token = wait_for_server(process)
            try:
                call("/api/scan", {"path": str(root)}, "wrong")
                raise AssertionError("a wrong token was accepted")
            except urllib.error.HTTPError as error:
                assert error.code == 403

            call("/api/scan", {"path": str(root)}, token)
            while (state := json.loads(call("/api/state")))["scan"]["running"]:
                time.sleep(0.5)
            assert not state["scan"]["error"], state["scan"]["error"]
            assert state["mode"] == "ai"
            found = {g: v["files"] for g, v in state["groups"].items() if v["files"]}
            print(found)
            # The HEIC sample is plain noise, so it only has to be read, not recognised.
            assert found.pop("photo", 0) + found.pop("unsure", 0) == 1
            assert found == {"screenshot": 1, "text": 1, "screenrec": 1, "error": 1}
            assert tree(root) == before

            assert state["groups"]["text"]["checked"] == 0
            call("/api/check-group", {"group": "text", "checked": True}, token)
            for group in ("screenshot", "text", "screenrec"):
                file = json.loads(call(f"/api/files?group={group}"))["files"][0]
                for kind in ("thumb", "full"):
                    assert call(f"/{kind}/{file['id']}")[:2] == b"\xff\xd8"
                result = json.loads(call("/api/move", {"group": group}, token))
                assert result["moved"] == 1, result
            assert len(list((root / "Лето 2016").iterdir())) == 2

            for batch in json.loads(call("/api/state"))["batches"]:
                result = json.loads(call("/api/undo", {"batch": batch["batch"]}, token))
                assert result["restored"] == 1, result
            assert tree(root) == before
            print("OK")
        finally:
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], check=False)
            else:
                process.terminate()
            process.wait()


if __name__ == "__main__":
    main()
