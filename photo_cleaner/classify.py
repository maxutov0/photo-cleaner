"""Decide the review group of a file from its name, metadata and model output."""

import re
from dataclasses import dataclass, field

GROUPS = ("screenshot", "text", "screenrec", "document", "unsure", "photo", "error")

SCREENSHOT_NAME = re.compile(
    r"screen[ _-]?shot|screen[ _-]?cap|скриншот|(снимок|снимки)[ _]экрана"
    r"|^(снимок|capture)\s?\(?\d*\)?\.png$",
    re.IGNORECASE,
)
SCREENREC_NAME = re.compile(
    r"screen[ _-]?rec|запис[ьи][ _]экрана|xrecorder|az_?recorder|rpreplay|bandicam|captura"
    r"|du_?recorder|mobizen",
    re.IGNORECASE,
)
DOCUMENT_NAME = re.compile(
    r"паспорт|справк|договор|диплом|аттестат|свидетельств|квитанц|удостоверен|доверенност"
    r"|passport|passaporto|diploma|contract|contratto|invoice|receipt|certificat|\bвиза\b|\bvisa\b",
    re.IGNORECASE,
)
PHONE_WIDTHS = {
    480,
    540,
    640,
    720,
    750,
    828,
    1080,
    1125,
    1170,
    1179,
    1206,
    1242,
    1284,
    1290,
    1320,
    1440,
}
DESKTOP_SIZES = {
    (1024, 768),
    (1280, 720),
    (1280, 800),
    (1280, 1024),
    (1360, 768),
    (1366, 768),
    (1440, 900),
    (1536, 864),
    (1600, 900),
    (1680, 1050),
    (1920, 1080),
    (1920, 1200),
    (2560, 1440),
    (2560, 1600),
    (2880, 1800),
    (3840, 2160),
}


@dataclass
class Signals:
    name: str
    folder: str = ""
    width: int = 0
    height: int = 0
    png: bool = False
    camera: bool = False
    probs: dict[str, float] = field(default_factory=dict)
    text: float = 0.0


@dataclass
class Verdict:
    group: str
    checked: bool
    score: float
    reason: str


def screen_sized(width: int, height: int) -> bool:
    if (width, height) in DESKTOP_SIZES:
        return True
    return width in PHONE_WIDTHS and height >= width * 1.7


def classify_image(s: Signals) -> Verdict:
    named = bool(SCREENSHOT_NAME.search(s.name) or SCREENSHOT_NAME.search(s.folder))
    if DOCUMENT_NAME.search(s.name):
        return Verdict("document", False, 1, "название похоже на документ")
    if not s.probs:
        if named and not s.camera:
            return Verdict("screenshot", True, 1, "название скриншота")
        if named or (s.png and not s.camera and screen_sized(s.width, s.height)):
            return Verdict("unsure", False, 0.5, "размер экрана или название скриншота")
        return Verdict("photo", False, 0, "")

    shot, text, document, photo = (s.probs[k] for k in ("screenshot", "text", "document", "photo"))
    # Losing a document costs more than one extra picture to review.
    if document >= 0.5 or (document >= 0.2 and s.text >= 0.03 and not named):
        return Verdict("document", False, document, "похоже на документ, чек или билет")
    if named:
        if s.camera:
            return Verdict("unsure", False, 0.6, "название скриншота, но есть данные камеры")
        return Verdict("screenshot", True, 1, "название скриншота")
    # Screenshots and text pictures are easily confused, so confidence is their sum.
    flat = shot + text
    on_screen = s.png or screen_sized(s.width, s.height)
    if shot >= text and flat >= 0.9 and photo < 0.05 and on_screen and not s.camera:
        return Verdict("screenshot", True, flat, "похоже на экран")
    if text > shot and flat >= 0.8 and photo < 0.1 and s.text >= 0.04:
        # Never checked in advance: a scanned contract looks the same as any text.
        return Verdict("text", False, flat, "почти весь кадр — текст")
    if shot >= 0.6:
        return Verdict("unsure", False, shot, "возможно, скриншот")
    if s.text < 0.02 and shot < 0.4 and text < 0.6:
        # CLIP sees some "text" in empty backgrounds; the detector found none.
        # Above that it is trusted: the detector misses small print on distant pages.
        return Verdict("photo", False, 0, "")
    if text >= 0.5:
        return Verdict("unsure", False, text, "возможно, просто текст")
    if s.text >= 0.15:
        return Verdict("unsure", False, 0.5, "много текста в кадре")
    if photo < 0.4:
        return Verdict("unsure", False, 1 - photo, "не похоже на обычное фото")
    return Verdict("photo", False, 0, "")


def classify_video(name: str, folder: str, frames: list[dict[str, float]]) -> Verdict:
    if SCREENREC_NAME.search(name) or SCREENREC_NAME.search(folder):
        return Verdict("screenrec", True, 1, "название записи экрана")
    if frames:
        lowest = min(p["screenshot"] for p in frames)
        if lowest >= 0.7:
            return Verdict("unsure", False, lowest, "видео похоже на запись экрана")
    return Verdict("photo", False, 0, "")
