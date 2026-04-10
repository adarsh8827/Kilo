from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any

from config import get_settings


def ingest_node(state: dict[str, Any]) -> dict[str, Any]:
    root = Path(state.get("project_root") or ".").resolve()
    settings = get_settings()
    exts = {e.strip().lower() for e in settings.supported_extensions.split(",") if e.strip()}
    skip_dirs = {".git", ".venv", "node_modules", "__pycache__", "dist", "build"}

    file_map: dict[str, str] = {}
    checksums: dict[str, str] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in skip_dirs]
        for fn in filenames:
            ext = Path(fn).suffix.lower()
            if ext not in exts:
                continue
            p = Path(dirpath) / fn
            rel = str(p.relative_to(root)).replace("\\", "/")
            try:
                text = p.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            file_map[rel] = text
            checksums[rel] = hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()

    return {"file_map": file_map, "checksums": checksums}
