"""Locations and Windows path helpers."""

import os
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("PHOTO_CLEANER_DATA", APP_DIR / "data"))
MODELS_DIR = DATA_DIR / "models"
THUMBS_DIR = DATA_DIR / "thumbs"
DB_PATH = DATA_DIR / "library.sqlite3"

# Created inside the scanned folder, so a move never leaves the drive.
QUARANTINE_NAME = "_photo-cleaner-removed"


def long_path(path: str) -> str:
    """Allow paths over 260 characters on Windows."""
    if sys.platform != "win32" or len(path) < 240 or path.startswith("\\\\?\\"):
        return path
    path = os.path.abspath(path)
    if path.startswith("\\\\"):
        return "\\\\?\\UNC\\" + path[2:]
    return "\\\\?\\" + path
