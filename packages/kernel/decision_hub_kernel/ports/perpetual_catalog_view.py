"""Lossless readable catalog objects; native prompt provenance remains required."""
from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from typing import Any

KEY = "catalog_bodies_view"
VERSION = "perpetual-catalog-bodies-view.v1"
ERROR = "perpetual_materials_view_invalid"


def canonical(value: Any) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
    )


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _identity(view: dict[str, Any]) -> dict[str, Any]:
    catalog = view["review_originals"]
    return dict(schema_version=VERSION, run_id=catalog["run_id"],
                request_hash=catalog["request_hash"], admission_ref=view["admission_ref"],
                task_binding_ref=view["task_binding_ref"])


def _entry(index: int, row: dict[str, Any]) -> dict[str, Any]:
    return dict(catalog_index=index, role=row["role"], source_kind=row["source_kind"],
                original_ref=row["original_ref"], source_ref=row["source_ref"])


def encode_catalog_bodies(view: dict[str, Any]) -> dict[str, Any]:
    if KEY in view:
        raise ValueError(ERROR)
    if "review_originals" not in view:
        return view
    rendered = deepcopy(view)
    entries = []
    for index, row in enumerate(rendered["review_originals"]["originals"]):
        # The separate FOMC protocol owns the event wrapper and its special hashes.
        if row.get("role") == "event_agenda":
            continue
        raw = row.get("body_json")
        if not isinstance(raw, str):
            raise ValueError(ERROR)
        try:
            body = json.loads(raw)
        except (ValueError, TypeError):
            continue
        if not isinstance(body, (dict, list)):
            continue
        entry = _entry(index, row)
        saving = len(canonical(raw).encode()) - len(canonical(body).encode())
        # Convert only when the readable form pays for its binding metadata.
        if saving <= len(canonical(entry).encode()) + 256:
            continue
        if raw != canonical(body) or _hash(raw) != row["source_ref"]["hash"]:
            raise ValueError(ERROR)
        row["body_json"] = body
        entries.append(entry)
    if not entries:
        return view
    rendered[KEY] = dict(_identity(view), entries=entries)
    return rendered if len(canonical(rendered).encode()) < len(canonical(view).encode()) else view


def _expand(view: dict[str, Any], run_id: str | None) -> dict[str, Any]:
    protocol = view[KEY]
    if not isinstance(protocol, dict) or set(protocol) != set(_identity(view)) | {"entries"}:
        raise ValueError(ERROR)
    if {k: v for k, v in protocol.items() if k != "entries"} != _identity(view):
        raise ValueError(ERROR)
    if run_id is not None and protocol["run_id"] != run_id:
        raise ValueError(ERROR)
    entries = protocol["entries"]
    if not isinstance(entries, list) or not entries:
        raise ValueError(ERROR)
    expanded = deepcopy(view)
    del expanded[KEY]
    rows = expanded["review_originals"]["originals"]
    previous = -1
    for entry in entries:
        index = entry["catalog_index"]
        if type(index) is not int or not previous < index < len(rows):
            raise ValueError(ERROR)
        row = rows[index]
        if entry != _entry(index, row) or row["role"] == "event_agenda":
            raise ValueError(ERROR)
        if not isinstance(row["body_json"], (dict, list)):
            raise ValueError(ERROR)
        text = canonical(row["body_json"])
        if _hash(text) != row["source_ref"]["hash"]:
            raise ValueError(ERROR)
        row["body_json"] = text
        previous = index
    if canonical(encode_catalog_bodies(expanded)) != canonical(view):
        raise ValueError(ERROR)
    return expanded


def expand_catalog_bodies(
    view: dict[str, Any], *, run_id: str | None = None,
) -> dict[str, Any]:
    if KEY not in view:
        return view
    try:
        return _expand(view, run_id)
    except (KeyError, IndexError, TypeError, ValueError, RecursionError, OverflowError) as exc:
        raise ValueError(ERROR) from exc
