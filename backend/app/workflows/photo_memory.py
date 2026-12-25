"""Local CLIP image/text encoding and evidence-backed photo analysis."""
from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

from app.workflows.memory_embedding import _to_safe_win_path

IMAGE_SIZE = 224
MEAN = np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32)
STD = np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32)
PHOTO_LABELS = {
    "cat": "猫", "dog": "狗", "bird": "鸟", "horse": "马", "deer": "鹿",
    "frog": "青蛙", "airplane": "飞机", "automobile": "小汽车", "truck": "卡车",
    "ship": "船", "coffee": "咖啡", "dessert": "甜点", "meal": "一餐食物",
    "mountain landscape": "山景", "beach": "海滩", "bridge": "桥",
    "city street": "街道", "flowers": "花卉", "book": "书籍", "indoor desk": "室内桌面",
}
PROMPTS = ("a photo of a {}.", "a photo showing {}.", "a clear picture of {}.")


def normalized(rows: np.ndarray) -> np.ndarray:
    return rows / np.maximum(np.linalg.norm(rows, axis=-1, keepdims=True), 1e-12)


class PhotoEncoder:
    def __init__(self, model_dir: Path):
        self.model_dir = model_dir

    @property
    def available(self) -> bool:
        return all((self.model_dir / name).is_file() for name in (
            "tokenizer.json", "text_model_quantized.onnx", "vision_model_quantized.onnx",
        ))

    def _session(self, kind: str):
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = 4
        return ort.InferenceSession(
            _to_safe_win_path(self.model_dir / f"{kind}_model_quantized.onnx"),
            sess_options=options, providers=["CPUExecutionProvider"],
        )

    @cached_property
    def vision(self):
        return self._session("vision")

    @cached_property
    def text(self):
        from tokenizers import Tokenizer

        tokenizer = Tokenizer.from_file(_to_safe_win_path(self.model_dir / "tokenizer.json"))
        tokenizer.enable_truncation(max_length=77)
        tokenizer.enable_padding(length=77, pad_id=49407, pad_token="<|endoftext|>")
        return self._session("text"), tokenizer

    def encode_images(self, images: list[Image.Image]) -> np.ndarray:
        crops = [ImageOps.fit(image.convert("RGB"), (IMAGE_SIZE, IMAGE_SIZE), Image.Resampling.BICUBIC)
                 for image in images]
        pixels = np.asarray(crops, dtype=np.float32) / 255
        pixels = ((pixels - MEAN) / STD).transpose(0, 3, 1, 2).copy()
        return normalized(self.vision.run(None, {"pixel_values": pixels})[0])

    def encode_texts(self, texts: list[str]) -> np.ndarray:
        session, tokenizer = self.text
        ids = np.array([item.ids for item in tokenizer.encode_batch(texts)], dtype=np.int64)
        return normalized(session.run(None, {"input_ids": ids})[0])

    def prototypes(self, labels, prompts=PROMPTS) -> np.ndarray:
        prompts = tuple(prompts)
        encoded = self.encode_texts([p.format(label) for label in labels for p in prompts])
        return normalized(encoded.reshape(len(labels), len(prompts), -1).mean(axis=1))

    @cached_property
    def photo_prototypes(self) -> np.ndarray:
        return self.prototypes(tuple(PHOTO_LABELS))


@dataclass(frozen=True)
class PhotoInput:
    digest: str
    dhash: str
    quality: dict
    image: Image.Image


def inspect_photo(raw: bytes) -> PhotoInput:
    with Image.open(io.BytesIO(raw)) as source:
        if source.width * source.height > 30_000_000:
            raise ValueError("image_dimensions_exceed_limit")
        oriented = ImageOps.exif_transpose(source).convert("RGB")
    gray = oriented.convert("L")
    tiny = np.asarray(gray.resize((9, 8), Image.Resampling.LANCZOS))
    bits = np.packbits((tiny[:, 1:] > tiny[:, :-1]).flatten())
    gray.thumbnail((384, 384))
    values = np.asarray(gray, dtype=np.float32)
    laplace = (4 * values[1:-1, 1:-1] - values[:-2, 1:-1] - values[2:, 1:-1]
               - values[1:-1, :-2] - values[1:-1, 2:])
    sharpness = float(laplace.var()) if laplace.size else 0.0
    clipped = float(max(np.mean(values <= 8), np.mean(values >= 247)))
    score = (0.5 * min(sharpness / 350, 1) + 0.3 * (1 - clipped)
             + 0.2 * min(min(oriented.size) / 720, 1))
    quality = {
        "width": oriented.width, "height": oriented.height,
        "sharpness": round(sharpness, 2), "clipped_fraction": round(clipped, 3),
        "score": round(score, 3),
        "usable": min(oriented.size) >= 96 and sharpness >= 16 and clipped <= 0.7,
    }
    return PhotoInput(hashlib.sha256(raw).hexdigest(), bits.tobytes().hex(), quality, oriented)


def classify_vectors(vectors: np.ndarray, prototypes: np.ndarray) -> np.ndarray:
    return vectors @ prototypes.T


def analyze_photo(raw: bytes, encoder: PhotoEncoder | None) -> dict:
    try:
        photo = inspect_photo(raw)
    except (OSError, ValueError, Image.DecompressionBombError, UnidentifiedImageError):
        return {"status": "invalid_image", "fields": {}}

    result = {
        "status": "low_quality" if not photo.quality["usable"] else "model_unavailable",
        "digest": photo.digest, "dhash": photo.dhash, "quality": photo.quality,
        "fields": {"scene": "unknown", "objects": [], "action": "unknown",
                   "event": "unknown", "notable": [], "extras": {}},
    }
    if not encoder or not encoder.available or not photo.quality["usable"]:
        return result

    vector = encoder.encode_images([photo.image])[0]
    scores = classify_vectors(vector[None, :], encoder.photo_prototypes)[0]
    best, second = sorted(range(len(scores)), key=lambda i: float(scores[i]), reverse=True)[:2]
    label = tuple(PHOTO_LABELS)[best]
    score = float(scores[best])
    margin = score - float(scores[second])
    result.update(image_embedding=vector.tolist(), status="uncertain", model="clip-vit-base-patch32-int8")
    if score >= 0.21 and margin >= 0.015:
        claim = {"label": PHOTO_LABELS[label], "model_label": label, "similarity": round(score, 4),
                 "margin": round(margin, 4), "evidence": "whole_image"}
        scenes = {"mountain landscape", "beach", "city street", "indoor desk"}
        if label in scenes:
            result["fields"]["scene"] = claim
        else:
            result["fields"]["objects"] = [claim]
        result.update(status="analyzed", caption=f"a photo showing {label}",
                      text_embedding=encoder.encode_texts([f"a photo showing {label}"])[0].tolist())
    return result


def near_duplicate(a: dict, b: dict, seconds: float) -> bool:
    if not a.get("dhash") or not b.get("dhash"):
        return False
    distance = (int(a["dhash"], 16) ^ int(b["dhash"], 16)).bit_count()
    x, y = a.get("image_embedding"), b.get("image_embedding")
    return distance <= 8 and (abs(seconds) <= 60 or
                              bool(x and y and float(np.dot(x, y)) >= 0.98))

