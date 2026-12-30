"""Embeddings: one vector per text, so a remembered fact is found by meaning, not only by its words.

Recall has two halves and this is the soft one. Keyword search already works in any language the
shop speaks, because Postgres indexes the words exactly as they were said; an embedding adds the
part that a shopkeeper means rather than says — "where does the flour come from" reaching a note
that says "aata Sharma ji se aata hai".

Three providers, chosen by `EMBEDDING_PROVIDER`:

- `azure`  an embedding deployment on the shop's own Azure resource (chat models do not embed).
- `local`  multilingual-e5-small over onnxruntime, downloaded once and cached on disk. Multilingual
           by training, so Hindi, Marathi, Hinglish and English share one vector space, and nothing
           here keys on a language or a word list.
- `hashing` a deterministic stand-in (hashed character trigrams) for tests and machines with no
           model and no network. It keeps the code path exercised; it is not a semantic model.

`auto` takes the first that is available. Every one of them is optional: with no embedding at all
every note is still stored and still found by its words.
"""

from __future__ import annotations

import hashlib
import logging
import os
from functools import lru_cache
from threading import Lock
from pathlib import Path
from typing import Protocol

from app.config import Settings, get_settings
from app.providers import azure
from app.providers.http import new_client, request_json

logger = logging.getLogger(__name__)

HASHING_DIMS = 512
LOCAL_MODEL = "intfloat/multilingual-e5-small"
LOCAL_FILES = {
    "tokenizer.json": "tokenizer.json",
    "model.onnx": "onnx/model_qint8_avx512_vnni.onnx",
    "config.json": "config.json",
    "tokenizer_config.json": "tokenizer_config.json",
}
LOCAL_DIMS = 384


class Embedder(Protocol):
    """Texts in, vectors out — one per text, or None where an embedding is not available."""

    name: str
    dims: int

    def embed_passages(self, texts: list[str]) -> list[list[float] | None]: ...

    def embed_query(self, text: str) -> list[float] | None: ...


class AzureEmbedder:
    """Azure OpenAI's embeddings endpoint, the same deployment surface as the chat models."""

    name = "azure"

    def __init__(self, *, base_url: str, api_key: str, model: str, timeout: float) -> None:
        if not base_url:
            raise ValueError("an Azure embedding provider needs an endpoint")
        self.base_url = base_url
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.dims = 0

    def _embed(self, texts: list[str]) -> list[list[float] | None]:
        if not texts:
            return []
        out: list[list[float] | None] = [None] * len(texts)
        with new_client(timeout=self.timeout) as client:
            body = request_json(
                client,
                "POST",
                f"{self.base_url}/embeddings",
                provider=self.name,
                attempts=2,
                headers={"api-key": self.api_key},
                json={"model": self.model, "input": texts},
            )
        for row in body.get("data") or []:
            index = row.get("index")
            vector = row.get("embedding")
            if isinstance(index, int) and 0 <= index < len(out) and isinstance(vector, list):
                out[index] = [float(value) for value in vector]
                self.dims = self.dims or len(vector)
        return out

    def embed_passages(self, texts: list[str]) -> list[list[float] | None]:
        return self._embed(texts)

    def embed_query(self, text: str) -> list[float] | None:
        vectors = self._embed([text])
        return vectors[0] if vectors else None


class LocalEmbedder:
    """multilingual-e5-small on onnxruntime: mean-pooled, normalised, one shared vector space.

    e5 expects the task prefix in the text itself, so a query is embedded as `query: …` and a note
    as `passage: …`; that is the model's own contract, not a word list. The model is downloaded
    once into `EMBEDDING_MODEL_DIR` and cached there; bake that directory into the image to avoid
    the first-use download.
    """

    name = "local"
    dims = LOCAL_DIMS

    def __init__(self, model_dir: Path, *, allow_download: bool = True) -> None:
        self.model_dir = model_dir
        self.allow_download = allow_download
        self._tokenizer = None
        self._session = None
        self._lock = Lock()

    def _files(self) -> list[Path]:
        return [self.model_dir / name for name in LOCAL_FILES]

    def available(self) -> bool:
        if all(path.exists() for path in self._files()):
            return True
        return self.allow_download

    def _download(self) -> None:
        self.model_dir.mkdir(parents=True, exist_ok=True)
        base = f"https://huggingface.co/{LOCAL_MODEL}/resolve/main"
        with new_client(timeout=180.0) as client:
            for name, remote in LOCAL_FILES.items():
                target = self.model_dir / name
                if target.exists():
                    continue
                logger.info("downloading embedding model file %s", remote)
                with client.stream("GET", f"{base}/{remote}", follow_redirects=True) as response:
                    response.raise_for_status()
                    tmp = target.with_suffix(target.suffix + ".part")
                    with tmp.open("wb") as handle:
                        for chunk in response.iter_bytes(1 << 20):
                            handle.write(chunk)
                    tmp.replace(target)

    def _load(self):
        # Startup warming and the first live query can overlap.
        with self._lock:
            return self._load_locked()

    def _load_locked(self):
        if self._session is not None:
            return self._session, self._tokenizer
        import onnxruntime  # noqa: PLC0415 - only the server that embeds pays for this import
        from tokenizers import Tokenizer  # noqa: PLC0415

        if not all(path.exists() for path in self._files()):
            self._download()
        tokenizer = Tokenizer.from_file(str(self.model_dir / "tokenizer.json"))
        if hasattr(tokenizer, "compile"):
            # tokenizers 1.x separates the tokenizer configuration from the batch encoder.
            from tokenizers import Padding, Truncation

            tokenizer.truncation = Truncation(max_length=256)
            tokenizer.padding = Padding()
            tokenizer = tokenizer.compile()
        else:
            tokenizer.enable_truncation(max_length=256)
            tokenizer.enable_padding()
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        options.enable_cpu_mem_arena = False
        options.enable_mem_pattern = False
        session = onnxruntime.InferenceSession(
            str(self.model_dir / "model.onnx"), sess_options=options, providers=["CPUExecutionProvider"]
        )
        self._tokenizer = tokenizer
        self._session = session
        return session, tokenizer

    def _embed(self, texts: list[str]) -> list[list[float] | None]:
        import numpy as np  # noqa: PLC0415

        if not texts:
            return []
        session, tokenizer = self._load()
        encoded = tokenizer.encode_batch(texts)
        ids = np.array([row.ids for row in encoded], dtype=np.int64)
        mask = np.array([row.attention_mask for row in encoded], dtype=np.int64)
        feeds = {"input_ids": ids, "attention_mask": mask}
        if "token_type_ids" in {item.name for item in session.get_inputs()}:
            feeds["token_type_ids"] = np.zeros_like(ids)
        # Avoid overlapping ONNX activation buffers on the small API container.
        with self._lock:
            hidden = session.run(None, feeds)[0]
        pooled = (hidden * mask[..., None]).sum(1) / np.clip(mask.sum(1, keepdims=True), 1e-9, None)
        norms = np.linalg.norm(pooled, axis=1, keepdims=True)
        pooled = pooled / np.clip(norms, 1e-9, None)
        return [[float(value) for value in row] for row in pooled]

    def embed_passages(self, texts: list[str]) -> list[list[float] | None]:
        return self._embed([f"passage: {text}" for text in texts])

    def embed_query(self, text: str) -> list[float] | None:
        vectors = self._embed([f"query: {text}"])
        return vectors[0] if vectors else None


class HashingEmbedder:
    """A deterministic stand-in: hashed character trigrams, L2-normalised, script-agnostic."""

    name = "hashing"
    dims = HASHING_DIMS

    def _one(self, text: str) -> list[float]:
        vector = [0.0] * self.dims
        cleaned = " ".join((text or "").lower().split())
        for word in cleaned.split() or [""]:
            padded = f"<{word}>"
            for i in range(max(1, len(padded) - 2)):
                digest = hashlib.blake2b(padded[i : i + 3].encode("utf-8"), digest_size=8).digest()
                bucket = int.from_bytes(digest[:4], "big") % self.dims
                vector[bucket] += 1.0 if digest[4] % 2 else -1.0
        norm = sum(value * value for value in vector) ** 0.5
        return [value / norm for value in vector] if norm else vector

    def embed_passages(self, texts: list[str]) -> list[list[float] | None]:
        return [self._one(text) for text in texts]

    def embed_query(self, text: str) -> list[float] | None:
        return self._one(text)


class NoEmbedder:
    """No vectors: notes are stored and found by their words alone."""

    name = "none"
    dims = 0

    def embed_passages(self, texts: list[str]) -> list[list[float] | None]:
        return [None] * len(texts)

    def embed_query(self, text: str) -> list[float] | None:
        return None


@lru_cache(maxsize=1)
def _local_embedder(model_dir: Path, allow_download: bool) -> LocalEmbedder:
    # Only model weights and the tokenizer are shared. Queries and vectors stay request-local.
    return LocalEmbedder(model_dir, allow_download=allow_download)


def embedder_for(settings: Settings) -> Embedder:
    choice = (settings.embedding_provider or "auto").strip().lower()
    model_dir = Path(
        os.path.expanduser(settings.embedding_model_dir or str(Path.home() / ".cache" / "meghna-embeddings" / "e5-small"))
    )
    azure_base = azure.base_url(settings.azure_text_endpoint or settings.azure_vision_endpoint)
    azure_ready = bool(settings.azure_api_key) and bool(azure_base) and bool(settings.azure_embedding_deployment)
    local = _local_embedder(model_dir, settings.embedding_allow_download)

    if choice == "azure":
        if not azure_ready:
            raise ValueError("Azure embeddings are selected but no deployment, key or endpoint is configured")
        return AzureEmbedder(
            base_url=azure_base,
            api_key=settings.azure_api_key,
            model=settings.azure_embedding_deployment,
            timeout=settings.embedding_timeout_seconds,
        )
    if choice == "local":
        return local
    if choice == "none":
        return NoEmbedder()
    if choice == "hashing":
        return HashingEmbedder()
    if choice == "auto":
        if azure_ready:
            return AzureEmbedder(
                base_url=azure_base,
                api_key=settings.azure_api_key,
                model=settings.azure_embedding_deployment,
                timeout=settings.embedding_timeout_seconds,
            )
        if local.available():
            return local
        return HashingEmbedder()
    raise ValueError(f"unknown embedding provider {settings.embedding_provider!r}")


def get_embedder() -> Embedder:
    return embedder_for(get_settings())
