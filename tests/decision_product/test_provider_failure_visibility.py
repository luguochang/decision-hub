"""Private originals prove a safe refusal projection; no external calls."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest
from sqlalchemy import event, select

from packages.kernel.decision_hub_kernel.application import (
    perpetual_analysis as analysis,
)
from packages.kernel.decision_hub_kernel.application.provider_input_receipts import (
    ProviderInputReceiptService,
    sha,
)
from packages.kernel.decision_hub_kernel.persistence.db import (
    RunRecord,
    RunRoleOutputRecord,
)
from tests.dsh_native.test_provider_input_receipts import (
    active as active,  # noqa: PLC0414 -- pytest fixture registration
)
from tests.dsh_native.test_provider_input_receipts import finish
from tests.dsh_native.test_provider_input_receipts import (
    inputs as inputs,  # noqa: PLC0414 -- pytest fixture registration
)
from tests.research.test_full_method_v2_bundle import (
    forbid_external_connections as forbid_external_connections,  # noqa: PLC0414
)

pytestmark = pytest.mark.usefixtures("forbid_external_connections")


def original(
    active: Any,
    message: str = "You have no credits remaining. Add credits at https://invalid.example/private",
    *, failure_code: str = "PI_AI_ERROR",
) -> tuple[Any, Any, Any]:
    setup, payload = active
    service = ProviderInputReceiptService(setup.database)
    recorded = service.record_input(payload)
    body = json.dumps(
        {
            "finish": {
                "type": "finish",
                "reason": {"kind": "error", "failure": {"code": failure_code, "message": message}},
            },
            "usage_chunks": [],
        },
        separators=(",", ":"),
    )
    submitted = finish(payload, recorded).model_copy(
        update={
            "status": "error",
            "error_code": "dsh_provider_failed",
            "finish_json": body,
            "finish_hash": sha(body),
        }
    )
    saved = service.record_finish(submitted)
    with setup.database.session() as session:
        run = session.get(RunRecord, payload.run_id)
        assert run is not None
        run.status, run.error_code = "failed", "dsh_turn_error"
    return setup, payload, saved


def query(setup: Any, monkeypatch: pytest.MonkeyPatch, *, owner: str = "owner") -> Any:
    admission = {
        "owner_id": owner,
        "partition": {"instrument_id": "okx:BTC-USDT-SWAP"},
        "context": {"horizon": "4h"},
    }
    monkeypatch.setattr(
        analysis,
        "read_perpetual_admission_identity_in_session",
        lambda session, run: (admission, {"ref": "controlled", "hash": "a" * 64}),
    )
    return analysis.PerpetualAnalysisQuery(setup.database, None, None)


def test_authenticated_refusal_metadata_preserves_original_failure(
    active: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup, payload, saved = original(active)
    statements: list[str] = []
    event.listen(
        setup.database.engine,
        "before_cursor_execute",
        lambda c, u, sql, p, x, m: statements.append(sql),
    )
    row = query(setup, monkeypatch).read("owner", payload.run_id, metadata_only=True)
    assert row.get("failure_cause") == {
        "code": "provider_credits_rejected",
        "known_at": saved.reference.recorded_at.isoformat().replace("+00:00", "Z"),
        "source_ref": {
            "output_id": saved.reference.output_id,
            "payload_hash": saved.reference.payload_hash,
        },
    }
    assert row["run_status"] == "failed" and row["error_code"] == "dsh_turn_error"
    assert all(
        row[key] is None
        for key in ("reason", "final_probabilities", "action", "score", "report_error")
    )
    assert "https:" not in json.dumps(row) and "credits remaining" not in json.dumps(row)
    assert not any(
        sql.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE")) for sql in statements
    )


@pytest.mark.parametrize("damage", ["hash", "input", "run", "time", "unknown", "status"])
def test_unverified_or_unrelated_original_has_no_refusal(
    active: Any, monkeypatch: pytest.MonkeyPatch, damage: str
) -> None:
    setup, payload, saved = original(
        active, "unrelated failure" if damage == "unknown" else "You have no credits remaining."
    )
    with setup.database.session() as session:
        record = session.get(RunRoleOutputRecord, saved.reference.output_id)
        assert record is not None
        value = json.loads(record.payload_json)
        if damage == "hash":
            record.payload_hash = "f" * 64
        elif damage in {"input", "run", "time"}:
            if damage == "input":
                value["submit"]["input_ref"]["payload_hash"] = "e" * 64
            if damage == "run":
                value["submit"]["run_id"] = "different-run"
            if damage == "time":
                value["known_at"] = "2000-01-01T00:00:00Z"
            record.payload_json = json.dumps(value, sort_keys=True, separators=(",", ":"))
            record.payload_hash = sha(record.payload_json)
        elif damage == "status":
            run = session.get(RunRecord, payload.run_id)
            assert run is not None
            run.status = "completed"
    row = query(setup, monkeypatch).read("owner", payload.run_id, metadata_only=True)
    assert row.get("failure_cause") is None
    assert row["error_code"] == "dsh_turn_error"


def test_owner_check_precedes_provider_read(active: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    setup, payload, _ = original(active)
    with pytest.raises(PermissionError, match="owner_mismatch"):
        query(setup, monkeypatch, owner="another").read("owner", payload.run_id, metadata_only=True)


def _later_material(database: Any, run_id: str) -> tuple[Any, Any]:
    from packages.kernel.decision_hub_kernel.application.provider_input_receipts import (
        _address,
        observation_json,
    )
    from packages.kernel.decision_hub_kernel.ports.provider_input import (
        ProviderFinishOriginal,
        ProviderInputOriginal,
    )

    with database.session() as session:
        row = session.scalar(
            select(RunRoleOutputRecord).where(
                RunRoleOutputRecord.run_id == run_id,
                RunRoleOutputRecord.role.like("model_finish:%"),
            )
        )
        assert row is not None
        first = ProviderFinishOriginal.model_validate_json(row.payload_json)
        input_row = session.get(RunRoleOutputRecord, first.submit.input_ref.output_id)
        assert input_row is not None
        old_input = ProviderInputOriginal.model_validate_json(input_row.payload_json)
        at = first.known_at + timedelta(seconds=1)
        submitted = old_input.submit.model_copy(update={"dispatch_id": "later-private-dispatch"})
        later_input = old_input.model_copy(update={"submit": submitted, "known_at": at})
        output_id, role, schema = _address(submitted)
        raw = observation_json(later_input.model_dump(mode="json"))
        session.add(
            RunRoleOutputRecord(
                output_id=output_id,
                run_id=run_id,
                role=role,
                schema_version=schema,
                payload_json=raw,
                payload_hash=sha(raw),
                created_at=at,
            )
        )
        finish_submit = first.submit.model_copy(
            update={
                "dispatch_id": submitted.dispatch_id,
                "input_ref": first.submit.input_ref.model_copy(
                    update={"output_id": output_id, "payload_hash": sha(raw)}
                ),
            }
        )
        # An offset timestamp must compare by instant, not ISO string order.
        later = first.model_copy(
            update={
                "submit": finish_submit,
                "known_at": (at + timedelta(seconds=1)).astimezone(timezone(timedelta(hours=8))),
            }
        )
    return later, _address(finish_submit)


def _assert_tied_latest_unknown(
    database: Any,
    run_id: str,
    schema: str,
    known_at: datetime,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with database.session() as session:
        session.add(
            RunRoleOutputRecord(
                output_id="ambiguous-finish",
                run_id=run_id,
                role="model_finish:ambiguous",
                schema_version=schema,
                payload_json="{}",
                payload_hash=sha("{}"),
                created_at=known_at.astimezone(UTC),
            )
        )
    assert (
        query(type("Setup", (), {"database": database})(), monkeypatch)
        .read("owner", run_id, metadata_only=True)
        .get("failure_cause")
        is None
    )


def assert_latest_controls(database: Any, run_id: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from packages.kernel.decision_hub_kernel.application.provider_input_receipts import (
        observation_json,
    )

    later, address = _later_material(database, run_id)
    output_id, role, schema = address
    for mode in ("noncredits", "completed", "corrupt", "schema", "credits"):
        body = {
            "finish": {
                "type": "finish",
                "reason": {
                    "kind": "stop" if mode == "completed" else "error",
                    "failure": {
                        "code": "PI_AI_ERROR",
                        "message": "Other error"
                        if mode == "noncredits"
                        else "You have no credits remaining.",
                    },
                },
            },
            "usage_chunks": [],
        }
        raw_finish = observation_json(body)
        submit = later.submit.model_copy(
            update={
                "finish_json": raw_finish,
                "finish_hash": sha(raw_finish),
                "status": "completed" if mode == "completed" else "error",
                "error_code": None if mode == "completed" else "dsh_provider_failed",
            }
        )
        value = later.model_copy(update={"submit": submit})
        raw = observation_json(value.model_dump(mode="json"))
        with database.session() as session:
            record = session.get(RunRoleOutputRecord, output_id)
            if record is None:
                record = RunRoleOutputRecord(output_id=output_id, run_id=run_id, role=role)
                session.add(record)
            record.schema_version = "broken" if mode == "schema" else schema
            record.payload_json = raw + " " if mode == "corrupt" else raw
            record.payload_hash = sha(raw)
            record.created_at = later.known_at.astimezone(UTC)
        row = query(type("Setup", (), {"database": database})(), monkeypatch).read(
            "owner", run_id, metadata_only=True
        )
        cause = row.get("failure_cause")
        assert (cause is not None) == (mode == "credits"), mode
        if cause is not None:
            assert cause["source_ref"]["output_id"] == output_id
    _assert_tied_latest_unknown(database, run_id, schema, later.known_at, monkeypatch)


def test_latest_finish_does_not_resurrect_old_refusal(
    active: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup, payload, _ = original(active)
    assert_latest_controls(setup.database, payload.run_id, monkeypatch)
