"""Precompute CLIP text embeddings, so the app needs no text encoder.

uv run --group tools python tools/build_prompts.py <dir with text.onnx and tokenizer.json>
"""

import json
import sys
from pathlib import Path

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

PROMPTS = {
    "photo": [
        "a photo of a person",
        "a selfie",
        "a group photo of friends and family",
        "a photo of a landscape",
        "a photo of a city street with buildings and signs",
        "a photo of food on a table",
        "a photo of an animal",
        "a photo of a room interior",
        "a photo of a car",
        "a photo of an object",
        "a photo of an event, a party or a concert",
        "a drawing or a painting",
    ],
    "screenshot": [
        "a screenshot of a phone",
        "a screenshot of a chat conversation in a messenger app",
        "a screenshot of a website",
        "a screenshot of a computer desktop with windows",
        "a screenshot of a mobile app user interface",
        "a screenshot of a video game with interface",
        "a screenshot of a map application",
        "a screenshot of program code",
    ],
    "text": [
        "an image with only text on a plain background",
        "a quote written on a plain background",
        "a photo of a page of a book with text",
        "a photo of handwritten notes in a notebook",
        "a photo of a whiteboard or blackboard with writing",
        "a presentation slide with text",
    ],
    "document": [
        "a photo of a passport or an identity card",
        "a scan of an official document with a stamp and signature",
        "a photo of a receipt or an invoice",
        "a certificate or a diploma",
        "a signed contract",
        "a photo of a bank card",
        "a ticket or a boarding pass",
        "a medical report or a prescription",
    ],
}


def main() -> None:
    source = Path(sys.argv[1])
    tokenizer = Tokenizer.from_file(str(source / "tokenizer.json"))
    session = ort.InferenceSession(str(source / "text.onnx"), providers=["CPUExecutionProvider"])
    embeddings, class_of = [], []
    for index, prompts in enumerate(PROMPTS.values()):
        for prompt in prompts:
            ids = np.array([tokenizer.encode(prompt).ids], np.int64)
            vector = session.run(["text_embeds"], {"input_ids": ids})[0][0]
            embeddings.append([round(float(v), 5) for v in vector / np.linalg.norm(vector)])
            class_of.append(index)
    target = Path(__file__).resolve().parent.parent / "photo_cleaner" / "prompts.json"
    target.write_text(
        json.dumps({"classes": list(PROMPTS), "class_of": class_of, "embeddings": embeddings}),
        "utf-8",
    )
    print(f"{len(embeddings)} prompts -> {target}")


if __name__ == "__main__":
    main()
