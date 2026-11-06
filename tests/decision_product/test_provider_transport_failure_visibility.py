"""Structured transport failures share the existing authenticated-original guards."""

from __future__ import annotations

import json
from datetime import UTC
from typing import Any

import pytest

from packages.kernel.decision_hub_kernel.application.provider_input_receipts import (
    observation_json,
    sha,
)
from packages.kernel.decision_hub_kernel.persistence.db import RunRoleOutputRecord
from tests.decision_product.test_provider_failure_visibility import (
    _assert_tied_latest_unknown,
    _later_material,
    original,
    query,
)
from tests.dsh_native.test_provider_input_receipts import (
    active as active,  # noqa: PLC0414 -- pytest fixture registration
)
from tests.dsh_native.test_provider_input_receipts import (
    inputs as inputs,  # noqa: PLC0414 -- pytest fixture registration
)
from tests.research.test_full_method_v2_bundle import (
    forbid_external_connections as forbid_external_connections,  # noqa: PLC0414
)

pytestmark = pytest.mark.usefixtures("forbid_external_connections")


def test_authenticated_transport_failure_is_safe_metadata(
    active: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup, payload, saved = original(
        active,
        "Connection error https://invalid.example/private secret",
        failure_code="TRANSPORT",
    )
    row = query(setup, monkeypatch).read("owner", payload.run_id, metadata_only=True)
    assert row.get("failure_cause") == {
        "code": "provider_transport_failed",
        "known_at": saved.reference.recorded_at.isoformat().replace("+00:00", "Z"),
        "source_ref": {
            "output_id": saved.reference.output_id,
            "payload_hash": saved.reference.payload_hash,
        },
    }
    assert row["run_status"] == "failed" and row["error_code"] == "dsh_turn_error"
    assert all(row[key] is None for key in ("reason", "final_probabilities", "action", "score"))
    assert not any(text in json.dumps(row) for text in ("https:", "secret", "Connection error"))


def _restore(database: Any, output_id: str, raw: str) -> None:
    with database.session() as session:
        record = session.get(RunRoleOutputRecord, output_id)
        assert record is not None
        record.payload_json, record.payload_hash = raw, sha(raw)
        record.schema_version = "research-provider-finish.v1"


def _assert_code_boundaries(
    setup: Any, payload: Any, output_id: str, raw: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    for code in ("PI_AI_ERROR", "transport", "TRANSPORT_TIMEOUT", "AUTH", "TRANSPORT"):
        value = json.loads(raw)
        body = json.loads(value["submit"]["finish_json"])
        body["finish"]["reason"]["failure"] = {
            "code": code,
            "message": (
                "You have no credits remaining." if code == "TRANSPORT" else "Connection error"
            ),
        }
        value["submit"]["finish_json"] = observation_json(body)
        value["submit"]["finish_hash"] = sha(value["submit"]["finish_json"])
        _restore(setup.database, output_id, observation_json(value))
        cause = query(setup, monkeypatch).read("owner", payload.run_id).get("failure_cause")
        assert (cause is not None) == (code == "TRANSPORT"), code
        if cause is not None:
            assert cause["code"] == "provider_transport_failed"
    _restore(setup.database, output_id, raw)


def _assert_original_boundaries(
    setup: Any, payload: Any, output_id: str, raw: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    for damage in ("hash", "input", "schema", "future", "submit_code", "kind"):
        _restore(setup.database, output_id, raw)
        with setup.database.session() as session:
            record = session.get(RunRoleOutputRecord, output_id)
            assert record is not None
            value = json.loads(raw)
            if damage == "hash":
                record.payload_hash = "f" * 64
            elif damage == "schema":
                record.schema_version = "research-provider-finish.future"
            else:
                if damage == "input":
                    value["submit"]["input_ref"]["payload_hash"] = "e" * 64
                elif damage == "future":
                    value["known_at"] = "2999-01-01T00:00:00Z"
                elif damage == "submit_code":
                    value["submit"]["error_code"] = "provider_timeout"
                elif damage == "kind":
                    body = json.loads(value["submit"]["finish_json"])
                    body["finish"]["reason"]["kind"] = "stop"
                    value["submit"]["finish_json"] = observation_json(body)
                    value["submit"]["finish_hash"] = sha(value["submit"]["finish_json"])
                record.payload_json = observation_json(value)
                record.payload_hash = sha(record.payload_json)
        cause = query(setup, monkeypatch).read("owner", payload.run_id).get("failure_cause")
        assert cause is None, damage
    _restore(setup.database, output_id, raw)


def _store_later(database: Any, value: Any, address: Any, mode: str) -> None:
    output_id, role, schema = address
    body = {
        "finish": {
            "type": "finish",
            "reason": {
                "kind": "stop" if mode == "completed" else "error",
                "failure": {
                    "code": "TRANSPORT" if mode == "transport" else "PI_AI_ERROR",
                    "message": "Connection error",
                },
            },
        },
        "usage_chunks": [],
    }
    raw_finish = observation_json(body)
    submit = value.submit.model_copy(
        update={
            "finish_json": raw_finish,
            "finish_hash": sha(raw_finish),
            "status": "completed" if mode == "completed" else "error",
            "error_code": None if mode == "completed" else "dsh_provider_failed",
        }
    )
    raw = observation_json(value.model_copy(update={"submit": submit}).model_dump(mode="json"))
    with database.session() as session:
        session.add(
            RunRoleOutputRecord(
                output_id=output_id,
                run_id=submit.run_id,
                role=role,
                schema_version="future" if mode == "schema" else schema,
                payload_json=raw + " " if mode == "corrupt" else raw,
                payload_hash=sha(raw),
                created_at=value.known_at.astimezone(UTC),
            )
        )


def _assert_latest_boundaries(setup: Any, payload: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    later, address = _later_material(setup.database, payload.run_id)
    for mode in ("unknown", "completed", "corrupt", "schema", "transport"):
        with setup.database.session() as session:
            record = session.get(RunRoleOutputRecord, address[0])
            if record is not None:
                session.delete(record)
        _store_later(setup.database, later, address, mode)
        cause = query(setup, monkeypatch).read("owner", payload.run_id).get("failure_cause")
        assert (cause is not None) == (mode == "transport"), mode
        if cause is not None:
            assert cause["code"] == "provider_transport_failed"
            assert cause["source_ref"]["output_id"] == address[0]
    _assert_tied_latest_unknown(
        setup.database, payload.run_id, address[2], later.known_at, monkeypatch
    )


def test_transport_requires_structured_authenticated_unique_latest_original(
    active: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup, payload, saved = original(active, "Connection error", failure_code="TRANSPORT")
    with setup.database.session() as session:
        record = session.get(RunRoleOutputRecord, saved.reference.output_id)
        assert record is not None
        raw = record.payload_json
    _assert_code_boundaries(setup, payload, saved.reference.output_id, raw, monkeypatch)
    _assert_original_boundaries(setup, payload, saved.reference.output_id, raw, monkeypatch)
    _assert_latest_boundaries(setup, payload, monkeypatch)
