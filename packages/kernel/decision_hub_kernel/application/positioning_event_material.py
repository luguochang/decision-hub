"""Resolve the small event index; large public originals remain on D disk."""

import hashlib
import json
import os
from pathlib import Path
from typing import Any

INDEX = Path(__file__).resolve().parents[4] / "packs/events/material.v1.json"


def read_event_material(
    material_path: Path | None = None, *, index_path: Path = INDEX
) -> tuple[dict[str, Any], Path | None]:
    configured = os.getenv("DECISION_HUB_POSITIONING_EVENTS", "").strip()
    path = material_path or (Path(configured) if configured else None)
    expected = None
    if path is None:
        if not index_path.exists():
            return {}, None
        index = json.loads(index_path.read_bytes())
        if index.get("schema_version") != "positioning-event-index.v1":
            raise ValueError("event_material_index_invalid")
        path, expected = Path(index["path"]), index["sha256"]
    raw = path.read_bytes()
    if expected is not None and hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("event_material_sha256_mismatch")
    body = json.loads(raw)
    if not isinstance(body, dict):
        raise ValueError("event_material_invalid")
    return body, path
