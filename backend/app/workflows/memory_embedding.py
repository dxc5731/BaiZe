"""轻量中文语义向量化服务（支持本地 ONNX bge-small-zh-v1.5 / 远端 Embedding API / 离线词法兜底）。

设计原则：
1. 零重型向量数据库依赖：配合 NumPy 向量化点积，单用户数百条记忆检索耗时 < 1ms；
2. 优先使用本地离线 ONNX 模型（backend/embed_models/bge-small-zh-v1.5/，与 ASR/声纹共享 onnxruntime），
   完全离线、零调用费用、单句 CPU 推理约 8~15ms；
3. 若配置了远端 OpenAI 兼容 Embedding API（BAIZE_EMBED_API_KEY / DASHSCOPE_API_KEY），也可无缝切换；
4. 若以上均未就绪，自动降级为确定性词法相似度（jieba 分词 + 字符 2-gram 混合），永不阻塞主链路。
"""

from __future__ import annotations

import logging
import os
import re
import threading
from pathlib import Path
from typing import Sequence

import httpx
import numpy as np

logger = logging.getLogger(__name__)

_BACKEND_DIR = Path(__file__).resolve().parents[2]
_DEFAULT_ONNX_DIR = _BACKEND_DIR / "embed_models" / "bge-small-zh-v1.5"
_BGE_QUERY_INSTRUCTION = "为这个句子生成表示以用于检索相关文章："

try:
    import jieba  # type: ignore[import-untyped]

    jieba.setLogLevel(logging.WARNING)
    _HAS_JIEBA = True
except Exception:
    _HAS_JIEBA = False

_STOP_CHARS = set("，。！？；：、（）()【】[]“”\"'‘’《》<>—-·… \t\r\n的了呢吗吧呀啊哦嗯哈就都也很挺真太我你他她它这那")


def _l2_normalize(vec: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vec))
    if norm <= 1e-12:
        return vec
    return vec / norm


def _to_safe_win_path(path: Path) -> str:
    """在 Windows 中文路径下转换为 8.3 短路径，避免 C++ ONNX/Tokenizer 读取异常。"""
    resolved = path.resolve()
    if os.name == "nt":
        try:
            import ctypes  # noqa: PLC0415

            buf = ctypes.create_unicode_buffer(1024)
            ret = ctypes.windll.kernel32.GetShortPathNameW(str(resolved), buf, len(buf))
            if ret > 0 and buf.value.isascii():
                return buf.value
        except Exception:
            pass
    return str(resolved)


def lexical_char_bigram_similarity(text_a: str, text_b: str) -> float:
    """原始字符 2-gram 重叠相似度（与 empathy_kernel 保持一致，供基线对照与离线兜底）。"""
    def _bigrams(text: str) -> set[str]:
        cleaned = re.sub(r"\s+", "", (text or "").lower())
        if len(cleaned) < 2:
            return {cleaned} if cleaned else set()
        return {cleaned[i:i + 2] for i in range(len(cleaned) - 1)}

    ga = _bigrams(text_a)
    gb = _bigrams(text_b)
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / max(1, min(len(ga), len(gb)))


def lexical_hybrid_similarity(text_a: str, text_b: str) -> float:
    """离线增强词法相似度（jieba 分词 + 字符 2-gram 融合），用于无向量模型时的稳健兜底。"""
    bg = lexical_char_bigram_similarity(text_a, text_b)
    if not _HAS_JIEBA:
        return bg

    def _tokens(text: str) -> set[str]:
        raw = [w.strip().lower() for w in jieba.lcut(text or "") if w.strip()]
        return {w for w in raw if len(w) >= 2 or (len(w) == 1 and w not in _STOP_CHARS)}

    ta = _tokens(text_a)
    tb = _tokens(text_b)
    if not ta or not tb:
        return bg
    word_sim = len(ta & tb) / max(1, min(len(ta), len(tb)))
    return round(0.55 * word_sim + 0.45 * bg, 6)


def cosine_similarity(vec_a: Sequence[float] | np.ndarray, vec_b: Sequence[float] | np.ndarray) -> float:
    a = np.asarray(vec_a, dtype=np.float32)
    b = np.asarray(vec_b, dtype=np.float32)
    if a.shape != b.shape or a.size == 0:
        return 0.0
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom <= 1e-12:
        return 0.0
    return float(np.dot(a, b) / denom)


def batch_cosine_similarity(query_vec: Sequence[float] | np.ndarray, matrix_vecs: Sequence[Sequence[float]]) -> np.ndarray:
    """用 NumPy 一次性计算查询向量与候选矩阵的余弦相似度（< 1ms）。"""
    if not matrix_vecs:
        return np.zeros((0,), dtype=np.float32)
    q = _l2_normalize(np.asarray(query_vec, dtype=np.float32))
    mat = np.asarray(matrix_vecs, dtype=np.float32)
    if mat.ndim != 2 or mat.shape[1] != q.shape[0]:
        return np.zeros((len(matrix_vecs),), dtype=np.float32)
    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    norms = np.where(norms <= 1e-12, 1.0, norms)
    mat_norm = mat / norms
    return np.clip(mat_norm @ q, -1.0, 1.0)


class MemoryEmbeddingService:
    """统一句向量编码器：本地 ONNX bge-small-zh-v1.5 优先，其次远端 Embedding API。"""

    def __init__(self, onnx_dir: Path | None = None) -> None:
        self._onnx_dir = onnx_dir
        self._lock = threading.Lock()
        self._session = None
        self._tokenizer = None
        self._input_names: list[str] = []
        self._model_name: str = "offline-lexical"
        self._init_attempted = False

    def _resolve_onnx_dir(self) -> Path:
        if self._onnx_dir is not None:
            return self._onnx_dir
        override = (os.environ.get("BAIZE_EMBED_MODEL_DIR") or "").strip()
        if override:
            return Path(override)
        return _DEFAULT_ONNX_DIR

    def _find_onnx_files(self) -> tuple[Path, Path] | None:
        base = self._resolve_onnx_dir()
        if not base.is_dir():
            return None
        tok = base / "tokenizer.json"
        if not tok.is_file():
            return None
        for fname in ("model_quantized.onnx", "model.int8.onnx", "model.onnx", "onnx/model_quantized.onnx", "onnx/model.onnx"):
            cand = base / fname
            if cand.is_file():
                return cand, tok
        return None

    @staticmethod
    def _resolve_remote_config() -> tuple[str, str, str] | None:
        api_key = (
            os.environ.get("BAIZE_EMBED_API_KEY")
            or os.environ.get("DASHSCOPE_API_KEY")
            or os.environ.get("DASHSCOPE API KEY")
            or ""
        ).strip()
        if not api_key:
            return None
        base_url = (
            os.environ.get("BAIZE_EMBED_BASE_URL")
            or "https://dashscope.aliyuncs.com/compatible-mode/v1"
        ).strip().rstrip("/")
        model = (os.environ.get("BAIZE_EMBED_MODEL") or "text-embedding-v3").strip()
        return base_url, api_key, model

    @property
    def backend_name(self) -> str:
        if self._ensure_onnx_loaded():
            return self._model_name
        remote = self._resolve_remote_config()
        if remote is not None:
            return f"remote:{remote[2]}"
        return "offline-lexical"

    @property
    def is_neural_available(self) -> bool:
        return self._ensure_onnx_loaded() or (self._resolve_remote_config() is not None)

    def is_onnx_present(self) -> bool:
        return self._find_onnx_files() is not None

    def _ensure_onnx_loaded(self) -> bool:
        if self._session is not None and self._tokenizer is not None:
            return True
        if self._init_attempted:
            return False
        with self._lock:
            if self._session is not None and self._tokenizer is not None:
                return True
            if self._init_attempted:
                return False
            self._init_attempted = True
            files = self._find_onnx_files()
            if files is None:
                return False
            model_path, tok_path = files
            try:
                import onnxruntime as ort  # noqa: PLC0415
                from tokenizers import Tokenizer  # noqa: PLC0415

                tokenizer = Tokenizer.from_file(_to_safe_win_path(tok_path))
                tokenizer.enable_truncation(max_length=256)
                tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")

                sess_opts = ort.SessionOptions()
                sess_opts.intra_op_num_threads = max(1, min(4, os.cpu_count() or 2))
                sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
                session = ort.InferenceSession(
                    _to_safe_win_path(model_path),
                    sess_options=sess_opts,
                    providers=["CPUExecutionProvider"],
                )
                self._tokenizer = tokenizer
                self._session = session
                self._input_names = [inp.name for inp in session.get_inputs()]
                self._model_name = f"onnx:{model_path.parent.name}/{model_path.name}"
                logger.info("本地中文句向量 ONNX 模型加载成功：%s", self._model_name)
                return True
            except Exception as exc:
                logger.warning("本地 ONNX 句向量加载失败，将回退远端或词法匹配：%s", exc)
                return False

    def _embed_onnx_batch(self, texts: list[str]) -> list[list[float]]:
        assert self._tokenizer is not None and self._session is not None
        encodings = self._tokenizer.encode_batch(texts)
        input_ids = np.array([e.ids for e in encodings], dtype=np.int64)
        attention_mask = np.array([e.attention_mask for e in encodings], dtype=np.int64)
        feeds: dict[str, np.ndarray] = {}
        if "input_ids" in self._input_names:
            feeds["input_ids"] = input_ids
        if "attention_mask" in self._input_names:
            feeds["attention_mask"] = attention_mask
        if "token_type_ids" in self._input_names:
            feeds["token_type_ids"] = np.array([e.type_ids for e in encodings], dtype=np.int64)

        outputs = self._session.run(None, feeds)
        hidden = np.asarray(outputs[0], dtype=np.float32)
        if hidden.ndim == 3:
            # BGE 系列标准使用 CLS pooling（索引 0 向量）
            pooled = hidden[:, 0, :]
        else:
            pooled = hidden
        norms = np.linalg.norm(pooled, axis=1, keepdims=True)
        norms = np.where(norms <= 1e-12, 1.0, norms)
        normalized = pooled / norms
        return [row.astype(np.float32).tolist() for row in normalized]

    def embed_texts_sync(self, texts: Sequence[str], *, is_query: bool = False) -> list[list[float]] | None:
        """同步批量编码文本，返回 L2 归一化向量列表；无神经后端时返回 None。"""
        clean_texts = [(t or "").strip() for t in texts]
        if not clean_texts:
            return []

        if self._ensure_onnx_loaded():
            inputs = [
                (_BGE_QUERY_INSTRUCTION + t) if (is_query and t) else (t or " ")
                for t in clean_texts
            ]
            return self._embed_onnx_batch(inputs)

        remote = self._resolve_remote_config()
        if remote is not None:
            base_url, api_key, model = remote
            try:
                with httpx.Client(timeout=httpx.Timeout(12.0, connect=5.0)) as client:
                    resp = client.post(
                        f"{base_url}/embeddings",
                        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                        json={"model": model, "input": [t or " " for t in clean_texts]},
                    )
                if resp.status_code == 200:
                    data = resp.json().get("data") or []
                    data.sort(key=lambda item: int(item.get("index", 0)))
                    vecs = [
                        _l2_normalize(np.asarray(item["embedding"], dtype=np.float32)).tolist()
                        for item in data
                    ]
                    if len(vecs) == len(clean_texts):
                        return vecs
            except Exception as exc:
                logger.warning("远端 Embedding API 调用失败，将降级词法匹配：%s", type(exc).__name__)
        return None

    async def embed_texts(self, texts: Sequence[str], *, is_query: bool = False) -> list[list[float]] | None:
        """异步批量编码：本地 ONNX 极速计算（<15ms），远端 API 走 httpx.AsyncClient。"""
        clean_texts = [(t or "").strip() for t in texts]
        if not clean_texts:
            return []

        if self._ensure_onnx_loaded():
            inputs = [
                (_BGE_QUERY_INSTRUCTION + t) if (is_query and t) else (t or " ")
                for t in clean_texts
            ]
            return self._embed_onnx_batch(inputs)

        remote = self._resolve_remote_config()
        if remote is not None:
            base_url, api_key, model = remote
            try:
                async with httpx.AsyncClient(timeout=httpx.Timeout(12.0, connect=5.0)) as client:
                    resp = await client.post(
                        f"{base_url}/embeddings",
                        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                        json={"model": model, "input": [t or " " for t in clean_texts]},
                    )
                if resp.status_code == 200:
                    data = resp.json().get("data") or []
                    data.sort(key=lambda item: int(item.get("index", 0)))
                    vecs = [
                        _l2_normalize(np.asarray(item["embedding"], dtype=np.float32)).tolist()
                        for item in data
                    ]
                    if len(vecs) == len(clean_texts):
                        return vecs
            except Exception as exc:
                logger.warning("异步远端 Embedding API 调用失败：%s", type(exc).__name__)
        return None

    def embed_one_sync(self, text: str, *, is_query: bool = False) -> list[float] | None:
        res = self.embed_texts_sync([text], is_query=is_query)
        return res[0] if res else None

    async def embed_one(self, text: str, *, is_query: bool = False) -> list[float] | None:
        res = await self.embed_texts([text], is_query=is_query)
        return res[0] if res else None


embedding_service = MemoryEmbeddingService()
