"""Download the networks used by the voice and photo checks (about 67 MB, once per server).

    python -m app.scripts.download_identity_models

They are stored in IDENTITY_MODELS_PATH. Each file must match a pinned SHA-256, so a changed or
corrupted download is refused. Nothing is downloaded while vivas run.
"""

import hashlib
import sys
from pathlib import Path

import httpx

from app.core.config import settings
from app.services.identity_models import MODELS, ModelFile


def _sha256(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fetch(model: ModelFile, folder: Path) -> None:
    target = folder / model.filename
    if target.is_file() and _sha256(target) == model.sha256:
        print(f"{model.filename}: already there")
        return
    partial = target.with_suffix(".part")
    try:
        with httpx.stream("GET", model.url, follow_redirects=True, timeout=60) as response:
            response.raise_for_status()
            with partial.open("wb") as f:
                for chunk in response.iter_bytes():
                    f.write(chunk)
        if _sha256(partial) != model.sha256:
            raise RuntimeError(f"{model.filename} does not match its expected checksum; it was not installed")
        partial.replace(target)
        print(f"{model.filename}: downloaded ({target.stat().st_size / 1e6:.0f} MB)")
    finally:
        partial.unlink(missing_ok=True)


def main() -> int:
    folder = settings.IDENTITY_MODELS_PATH
    folder.mkdir(parents=True, exist_ok=True)
    try:
        for model in MODELS:
            fetch(model, folder)
    except (httpx.HTTPError, OSError, RuntimeError) as e:
        print(f"Failed: {e}", file=sys.stderr)
        return 1
    print(f"Voice and photo checks are ready to use ({folder.resolve()}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
