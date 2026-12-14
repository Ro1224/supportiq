"""Makes sure the free embedding model (all-MiniLM-L6-v2, ~80 MB) is on disk.

ChromaDB downloads this model itself the first time it is needed, but with a short
network timeout and no retry, so one slow connection crashes the app. Here we download
it ourselves with a long timeout and several attempts, check its SHA-256 fingerprint,
and then let Chroma unpack it.

The Dockerfile runs this at build time, so the model is baked into the image:
    python -m app.ai.embedding_model
"""
from __future__ import annotations

import logging
import os
import sys
import time

import httpx
from chromadb.utils.embedding_functions.onnx_mini_lm_l6_v2 import ONNXMiniLM_L6_V2, _verify_sha256

log = logging.getLogger(__name__)

MODEL_FILES = ["config.json", "model.onnx", "special_tokens_map.json",
               "tokenizer_config.json", "tokenizer.json", "vocab.txt"]


def model_present() -> bool:
    folder = ONNXMiniLM_L6_V2.DOWNLOAD_PATH / ONNXMiniLM_L6_V2.EXTRACTED_FOLDER_NAME
    return all((folder / f).exists() for f in MODEL_FILES)


def _download(url: str, dest: str, timeout: float) -> None:
    tmp = dest + ".part"
    t = httpx.Timeout(timeout, connect=60.0)
    with httpx.stream("GET", url, timeout=t, follow_redirects=True) as resp:
        resp.raise_for_status()
        with open(tmp, "wb") as f:
            for block in resp.iter_bytes(chunk_size=1 << 16):
                f.write(block)
    if not _verify_sha256(tmp, ONNXMiniLM_L6_V2._MODEL_SHA256):
        os.remove(tmp)
        raise ValueError("downloaded file failed its SHA-256 check")
    os.replace(tmp, dest)


def ensure_model(attempts: int = 5, timeout: float = 120.0) -> bool:
    """Return True if the model is ready to use, downloading it if needed."""
    if model_present():
        return True
    os.makedirs(ONNXMiniLM_L6_V2.DOWNLOAD_PATH, exist_ok=True)
    archive = os.path.join(ONNXMiniLM_L6_V2.DOWNLOAD_PATH, ONNXMiniLM_L6_V2.ARCHIVE_FILENAME)
    url = os.environ.get("EMBEDDING_MODEL_URL", ONNXMiniLM_L6_V2.MODEL_DOWNLOAD_URL)
    for attempt in range(1, attempts + 1):
        try:
            if not (os.path.exists(archive) and _verify_sha256(archive, ONNXMiniLM_L6_V2._MODEL_SHA256)):
                print(f"Downloading embedding model (attempt {attempt}/{attempts}) from {url} ...", flush=True)
                _download(url, archive, timeout)
            ONNXMiniLM_L6_V2()._download_model_if_not_exists()  # archive is valid now: this only unpacks it
            print("Embedding model ready.", flush=True)
            return True
        except Exception as exc:  # network errors, timeouts, bad file
            print(f"  failed: {type(exc).__name__}: {exc}", flush=True)
            if attempt < attempts:
                time.sleep(min(5 * attempt, 20))
    return False


if __name__ == "__main__":
    ok = ensure_model()
    if not ok:
        print("WARNING: could not download the embedding model. The app will still start, using "
              "keyword-only search, and will try the download again on the next start.")
    sys.exit(0)  # never fail the Docker build because of the network
