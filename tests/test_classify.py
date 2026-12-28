import pytest

from photo_cleaner.classify import Signals, classify_image, classify_video


def probs(**known):
    rest = (1 - sum(known.values())) / (4 - len(known))
    return {k: known.get(k, rest) for k in ("photo", "screenshot", "text", "document")}


@pytest.mark.parametrize(
    ("signals", "group", "checked"),
    [
        (Signals("Screenshot_2016-01-02.png", probs=probs(screenshot=0.9)), "screenshot", True),
        (Signals("Снимок.PNG", probs=probs(photo=0.9)), "screenshot", True),
        (Signals("1.jpg", folder="Screenshots", probs=probs(photo=0.9)), "screenshot", True),
        (Signals("Screenshot.jpg", camera=True, probs=probs(photo=0.9)), "unsure", False),
        (Signals("Screenshot.png", probs=probs(document=0.8)), "document", False),
        (Signals("паспорт.jpg", probs=probs(text=0.99), text=0.4), "document", False),
        (Signals("1.jpg", probs=probs(document=0.3, text=0.65), text=0.3), "document", False),
        (Signals("1.jpg", probs=probs(text=0.95), text=0.3), "text", False),
        (Signals("1.jpg", probs=probs(text=0.6), text=0.3), "unsure", False),
        (Signals("1.png", png=True, probs=probs(screenshot=0.95)), "screenshot", True),
        (Signals("1.jpg", probs=probs(screenshot=0.95), text=0.3), "unsure", False),
        (Signals("page.jpg", probs=probs(text=0.86), text=0.001), "unsure", False),
        # A messenger photo without EXIF, with the size of a phone screen.
        (Signals("1.jpg", width=1080, height=1920, probs=probs(photo=0.95)), "photo", False),
        (Signals("shop.jpg", probs=probs(photo=0.9), text=0.05), "photo", False),
    ],
)
def test_image(signals, group, checked):
    verdict = classify_image(signals)
    assert (verdict.group, verdict.checked) == (group, checked)


def test_without_models_only_names_are_checked():
    assert classify_image(Signals("Скриншот 1.png")).checked
    unnamed = classify_image(Signals("1.png", png=True, width=1920, height=1080))
    assert (unnamed.group, unnamed.checked) == ("unsure", False)


def test_video():
    assert classify_video("Запись экрана 1.mp4", "", []).checked
    screen, scene = probs(screenshot=0.9), probs(photo=0.9)
    assert classify_video("1.mp4", "", [screen, screen]).group == "unsure"
    assert classify_video("1.mp4", "", [screen, scene]).group == "photo"
