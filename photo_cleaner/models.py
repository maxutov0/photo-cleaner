"""Local ONNX models: CLIP image encoder and PP-OCR text detector."""

import hashlib
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

import numpy as np
from PIL import Image

from .paths import APP_DIR, MODELS_DIR

HF = "https://huggingface.co"
FILES = {
    "clip-vision.onnx": (
        f"{HF}/Xenova/clip-vit-base-patch32/resolve/6b7c523703ae26e39be4b03774966f8571c7f523/onnx/vision_model_quantized.onnx",
        "583fd1110a514667812fee7d684952aaf82a99b959760c8d7dca7e0ab9839299",
        89117001,
    ),
    "text-detector.onnx": (
        f"{HF}/SWHL/RapidOCR/resolve/1cfba2e90fc938db55889873735088de210cc173/PP-OCRv4/ch_PP-OCRv4_det_infer.onnx",
        "d2a7720d45a54257208b1e13e36a8479894cb74155a5efe29462512d42f49da9",
        4745517,
    ),
}
PROMPTS_FILE = Path(__file__).with_name("prompts.json")

CLIP_MEAN = np.array([0.48145466, 0.4578275, 0.40821073], np.float32)
CLIP_STD = np.array([0.26862954, 0.26130258, 0.27577711], np.float32)
DET_MEAN = np.array([0.485, 0.456, 0.406], np.float32)
DET_STD = np.array([0.229, 0.224, 0.225], np.float32)
DET_SIDE = 640


def sha256(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def download() -> None:
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    for name, (url, digest, size) in FILES.items():
        target = MODELS_DIR / name
        if target.exists() and target.stat().st_size == size:
            continue
        part = target.with_suffix(".part")
        request = urllib.request.Request(url, headers={"User-Agent": "photo-cleaner"})
        with urllib.request.urlopen(request, timeout=60) as src, open(part, "wb") as dst:
            done = 0
            while chunk := src.read(1 << 20):
                dst.write(chunk)
                done += len(chunk)
                print(f"\rСкачиваю {name}: {done * 100 // size}%", end="", flush=True)
        print()
        if sha256(part) != digest:
            part.unlink()
            raise RuntimeError(f"{name}: контрольная сумма не совпала")
        os.replace(part, target)


def runtime_works() -> bool:
    """Try the models in a child process: an old CPU can crash the interpreter."""
    result = subprocess.run(
        [sys.executable, "-c", "from photo_cleaner.models import Models; Models().smoke_test()"],
        cwd=APP_DIR,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode:
        print(result.stderr.strip()[-600:])
    return result.returncode == 0


class Models:
    def __init__(self) -> None:
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.log_severity_level = 3
        # Leave one core free so the old computer stays usable.
        options.intra_op_num_threads = max(1, (os.cpu_count() or 2) - 1)

        def load(name: str):
            return ort.InferenceSession(
                str(MODELS_DIR / name), options, providers=["CPUExecutionProvider"]
            )

        self.clip = load("clip-vision.onnx")
        self.detector = load("text-detector.onnx")
        prompts = json.loads(PROMPTS_FILE.read_text("utf-8"))
        self.classes: list[str] = prompts["classes"]
        self.class_of = np.array(prompts["class_of"])
        self.embeddings = np.array(prompts["embeddings"], np.float32)

    def smoke_test(self) -> None:
        image = Image.new("RGB", (320, 240), "white")
        self.classify(image)
        self.text_coverage(image)

    def classify(self, image: Image.Image) -> dict[str, float]:
        """Probability per class; the whole frame is kept, not center-cropped."""
        side = 224
        scale = side / max(image.size)
        size = tuple(max(1, round(v * scale)) for v in image.size)
        canvas = Image.new("RGB", (side, side), (122, 116, 104))
        canvas.paste(
            image.resize(size, Image.Resampling.BICUBIC),
            ((side - size[0]) // 2, (side - size[1]) // 2),
        )
        x = (np.asarray(canvas, np.float32) / 255 - CLIP_MEAN) / CLIP_STD
        out = self.clip.run(["image_embeds"], {"pixel_values": x.transpose(2, 0, 1)[None]})[0][0]
        logits = 100 * self.embeddings @ (out / np.linalg.norm(out))
        # Best prompt of each class, so classes with more prompts get no advantage.
        best = np.array([logits[self.class_of == i].max() for i in range(len(self.classes))])
        p = np.exp(best - best.max())
        p /= p.sum()
        return dict(zip(self.classes, p.tolist()))

    def text_coverage(self, image: Image.Image) -> float:
        """Share of the frame covered by text lines."""
        scale = min(1.0, DET_SIDE / max(image.size))
        size = tuple(max(32, round(v * scale / 32) * 32) for v in image.size)
        rgb = np.asarray(image.resize(size, Image.Resampling.BILINEAR), np.float32) / 255
        x = ((rgb - DET_MEAN) / DET_STD).transpose(2, 0, 1)[None]
        out = self.detector.run(None, {self.detector.get_inputs()[0].name: x})[0][0, 0]
        return float((out > 0.3).mean())
