"""Share five repeated calendar columns; restore full source bytes before validation."""
from __future__ import annotations

import hashlib
from copy import deepcopy
from typing import Any

from .perpetual_catalog_view import ERROR, canonical

KEY = "macro_event_columns_view"
VERSION = "perpetual-macro-event-columns-view.v1"
FIELDS = ("family", "phase", "gaps", "time_precision", "card_state")
ENCODING = ("Each named event column contains integer indices into its values table. "
            "Replace only those cells to recover the complete calendar; other cells are literal.")


def _hash(body: Any) -> str:
    return hashlib.sha256(canonical(body).encode("utf-8")).hexdigest()


def _match(view: dict[str, Any], *, hashed: bool) -> tuple[int, dict[str, Any],
                                                         dict[str, Any]] | None:
    catalog = view.get("review_originals", {})
    if not isinstance(catalog, dict):
        return None
    rows = catalog.get("originals", [])
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        return None
    matches = [(i, row) for i, row in enumerate(rows)
               if row.get("source_kind") == "server_material"
               and row.get("role") == "macro_liquidity_context"]
    if len(matches) != 1:
        return None
    index, row = matches[0]
    body = row.get("body_json")
    if not isinstance(body, dict) or set(body) != {
        "schema_version", "parent_ref", "child_path", "macro_liquidity_context"
    }:
        return None
    if (body["schema_version"] != "perpetual-optional-research-original.v1"
            or body["child_path"] != "/macro_liquidity_context"
            or body["parent_ref"] != row.get("original_ref")
            or body["parent_ref"] != view.get("macro_liquidity_context_ref")):
        return None
    context = body["macro_liquidity_context"]
    if not isinstance(context, dict) or context.get("schema_version") != (
        "perpetual-macro-context.v1"
    ):
        return None
    calendar = context.get("event_catalog")
    if not isinstance(calendar, dict) or calendar.get("schema_version") != (
        "perpetual-research-event-calendar.v1"
    ):
        return None
    columns, events = calendar.get("events_columns"), calendar.get("events")
    if (not isinstance(columns, list) or not all(isinstance(key, str) for key in columns)
            or len(set(columns)) != len(columns) or not set(FIELDS) <= set(columns)
            or not isinstance(events, list) or not events
            or any(not isinstance(row, list) or len(row) != len(columns) for row in events)):
        return None
    if hashed and _hash(body) != row["source_ref"]["hash"]:
        raise ValueError(ERROR)
    return index, row, calendar


def _binding(view: dict[str, Any], index: int, row: dict[str, Any]) -> dict[str, Any]:
    catalog = view["review_originals"]
    return dict(schema_version=VERSION, encoding=ENCODING, run_id=catalog["run_id"],
                request_hash=catalog["request_hash"], admission_ref=view["admission_ref"],
                task_binding_ref=view["task_binding_ref"], catalog_index=index,
                original_ref=row["original_ref"], source_ref=row["source_ref"])


def encode_macro_event_columns(view: dict[str, Any]) -> dict[str, Any]:
    """Only already-readable, hash-proven canonical macro originals are eligible."""
    if KEY in view:
        raise ValueError(ERROR)
    match = _match(view, hashed=True)
    if match is None:
        return view
    rendered = deepcopy(view)
    selected = _match(rendered, hashed=True)
    assert selected is not None
    index, row, calendar = selected
    tables = []
    for name in FIELDS:
        column = calendar["events_columns"].index(name)
        values, by_value = [], {}
        for event in calendar["events"]:
            text = canonical(event[column])
            if text not in by_value:
                by_value[text] = len(values)
                values.append(event[column])
            event[column] = by_value[text]
        tables.append(dict(column_index=column, column_name=name, values=values))
    rendered[KEY] = deepcopy(dict(_binding(rendered, index, row), columns=tables))
    return rendered if len(canonical(rendered).encode()) < len(canonical(view).encode()) else view


def _restore(calendar: dict[str, Any], tables: Any) -> None:
    if not isinstance(tables, list) or len(tables) != len(FIELDS):
        raise ValueError(ERROR)
    seen = set()
    for table in tables:
        if not isinstance(table, dict) or set(table) != {"column_index", "column_name", "values"}:
            raise ValueError(ERROR)
        index, name, values = table["column_index"], table["column_name"], table["values"]
        if (type(index) is not int or not 0 <= index < len(calendar["events_columns"])
                or name not in FIELDS or name in seen
                or calendar["events_columns"][index] != name
                or not isinstance(values, list) or not values
                or len({canonical(value) for value in values}) != len(values)):
            raise ValueError(ERROR)
        seen.add(name)
        for event in calendar["events"]:
            code = event[index]
            if type(code) is not int or not 0 <= code < len(values):
                raise ValueError(ERROR)
            event[index] = deepcopy(values[code])


def _expand(view: dict[str, Any], run_id: str | None) -> dict[str, Any]:
    match = _match(view, hashed=False)
    if match is None:
        raise ValueError(ERROR)
    index, row, _calendar = match
    protocol = view[KEY]
    binding = _binding(view, index, row)
    if (not isinstance(protocol, dict) or set(protocol) != set(binding) | {"columns"}
            or {key: value for key, value in protocol.items() if key != "columns"} != binding
            or type(protocol["catalog_index"]) is not int
            or run_id is not None and protocol["run_id"] != run_id):
        raise ValueError(ERROR)
    expanded = deepcopy(view)
    del expanded[KEY]
    selected = _match(expanded, hashed=False)
    assert selected is not None
    _index, original, calendar = selected
    _restore(calendar, protocol["columns"])
    if _hash(original["body_json"]) != original["source_ref"]["hash"]:
        raise ValueError(ERROR)
    if canonical(encode_macro_event_columns(expanded)) != canonical(view):
        raise ValueError(ERROR)
    return expanded


def expand_macro_event_columns(
    view: dict[str, Any], *, run_id: str | None = None,
) -> dict[str, Any]:
    """Finite, nonrecursive references never change a source hash or parent identity."""
    if KEY not in view:
        return view
    try:
        return _expand(view, run_id)
    except (KeyError, IndexError, TypeError, ValueError, RecursionError, OverflowError) as error:
        raise ValueError(ERROR) from error
