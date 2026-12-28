import pytest
from PIL import Image

from photo_cleaner import db, paths, scan, server


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    data = tmp_path / "data"
    for module in (paths, db, scan, server):
        for name, value in {
            "DATA_DIR": data,
            "THUMBS_DIR": data / "thumbs",
            "DB_PATH": data / "library.sqlite3",
        }.items():
            if hasattr(module, name):
                monkeypatch.setattr(module, name, value)
    db.init()
    return data


@pytest.fixture
def con(data_dir):
    connection = db.connect()
    yield connection
    connection.close()


@pytest.fixture
def library(tmp_path):
    """Folder with a Cyrillic name, a nested copy, a photo and a broken file."""
    root = tmp_path / "Мои фото"
    (root / "Лето 2016").mkdir(parents=True)
    image = Image.new("RGB", (400, 300), "navy")
    image.save(root / "Снимок экрана 1.png")
    image.save(root / "Лето 2016" / "Screenshot_2.png")
    image.save(root / "IMG_0001.jpg")
    (root / "broken.jpg").write_bytes(b"not an image")
    Image.new("RGB", (32, 32)).save(root / "icon.png")
    return root
