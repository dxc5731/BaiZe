"""下载轻量中文句向量 ONNX 模型（bge-small-zh-v1.5 int8 量化版，约 24MB）到 backend/embed_models/。

支持优先从国内镜像 hf-mirror.com 下载，失败自动回退 huggingface.co。
"""

from __future__ import annotations

from pathlib import Path
import httpx

REPO_ROOT = Path(__file__).resolve().parents[2]
TARGET_DIR = REPO_ROOT / "backend" / "embed_models" / "bge-small-zh-v1.5"

FILES = {
    "tokenizer.json": [
        "https://hf-mirror.com/Xenova/bge-small-zh-v1.5/resolve/main/tokenizer.json",
        "https://huggingface.co/Xenova/bge-small-zh-v1.5/resolve/main/tokenizer.json",
    ],
    "model_quantized.onnx": [
        "https://hf-mirror.com/Xenova/bge-small-zh-v1.5/resolve/main/onnx/model_quantized.onnx",
        "https://huggingface.co/Xenova/bge-small-zh-v1.5/resolve/main/onnx/model_quantized.onnx",
    ],
}


def download_all() -> None:
    TARGET_DIR.mkdir(parents=True, exist_ok=True)
    for fname, urls in FILES.items():
        dst = TARGET_DIR / fname
        if dst.is_file() and dst.stat().st_size > 1024:
            print(f"[SKIP] 已存在: {dst} ({dst.stat().st_size:,} bytes)")
            continue
        ok = False
        for url in urls:
            print(f"[GET] {url} -> {dst}")
            try:
                with httpx.Client(timeout=httpx.Timeout(120.0, connect=15.0), follow_redirects=True) as client:
                    with client.stream("GET", url) as resp:
                        if resp.status_code != 200:
                            print(f"  HTTP {resp.status_code}, trying next mirror...")
                            continue
                        tmp = dst.with_suffix(dst.suffix + ".part")
                        total = 0
                        with tmp.open("wb") as f:
                            for chunk in resp.iter_bytes(chunk_size=65536):
                                if chunk:
                                    f.write(chunk)
                                    total += len(chunk)
                        tmp.replace(dst)
                        print(f"  [OK] {dst.name}: {total:,} bytes")
                        ok = True
                        break
            except Exception as exc:
                print(f"  [ERR] {type(exc).__name__}: {exc}")
        if not ok:
            raise RuntimeError(f"无法下载模型文件：{fname}")


if __name__ == "__main__":
    download_all()
