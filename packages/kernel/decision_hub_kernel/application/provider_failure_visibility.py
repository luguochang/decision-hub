"""Allowlisted refusal metadata from authenticated existing callback originals."""

from __future__ import annotations

from datetime import datetime
from typing import Literal, TypedDict

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..persistence.db import RunRecord, RunRoleOutputRecord, as_utc
from ..ports.provider_input import ProviderFinishOriginal
from .provider_input_receipts import (
    read_provider_finish_in_session,
    read_provider_input_in_session,
    strict_json,
)


class FailureSource(TypedDict):
    output_id: str
    payload_hash: str


class FailureCause(TypedDict):
    code: Literal["provider_credits_rejected"]
    known_at: str
    source_ref: FailureSource


def _credits_refusal(original: ProviderFinishOriginal) -> bool:
    submit = original.submit
    if submit.status != "error" or submit.error_code != "dsh_provider_failed":
        return False
    body = strict_json(submit.finish_json)
    finish = body.get("finish") if isinstance(body, dict) else None
    reason = finish.get("reason") if isinstance(finish, dict) else None
    failure = reason.get("failure") if isinstance(reason, dict) else None
    return bool(
        isinstance(reason, dict)
        and reason.get("kind") == "error"
        and isinstance(failure, dict)
        and failure.get("code") == "PI_AI_ERROR"
        and isinstance(failure.get("message"), str)
        and failure["message"].startswith("You have no credits remaining.")
    )


def read_provider_failure_in_session(session: Session, run: RunRecord) -> FailureCause | None:
    if run.status != "failed" or run.error_code != "dsh_turn_error":
        return None
    # Select by ledger time before parsing any payload; unknown latest stays unknown.
    rows = session.execute(
        select(RunRoleOutputRecord.output_id, RunRoleOutputRecord.created_at).where(
            RunRoleOutputRecord.run_id == run.run_id,
            or_(
                RunRoleOutputRecord.schema_version == "research-provider-finish.v1",
                RunRoleOutputRecord.role.like("model_finish:%"),
            ),
        )
    ).all()
    candidates: list[tuple[datetime, str]] = []
    for output_id, created_at in rows:
        at = as_utc(created_at)
        if at is None:
            return None
        candidates.append((at, output_id))
    if not candidates:
        return None
    latest_at = max(at for at, _ in candidates)
    latest = [output_id for at, output_id in candidates if at == latest_at]
    if len(latest) != 1:
        return None
    row = session.get(RunRoleOutputRecord, latest[0], populate_existing=True)
    if row is None:
        return None
    try:
        # Untrusted parse only locates the input; it never grants classification.
        candidate = ProviderFinishOriginal.model_validate_json(row.payload_json)
        if candidate.submit.run_id != run.run_id:
            return None
        original, _ = read_provider_input_in_session(session, candidate.submit.input_ref)
        finished = read_provider_finish_in_session(session, original)
        if finished is None:
            return None
        value, reference = finished
        if (
            reference.output_id != row.output_id
            or reference.payload_hash != row.payload_hash
            or value.submit.run_id != run.run_id
            or not _credits_refusal(value)
        ):
            return None
        return {
            "code": "provider_credits_rejected",
            "known_at": value.known_at.isoformat().replace("+00:00", "Z"),
            "source_ref": {
                "output_id": reference.output_id,
                "payload_hash": reference.payload_hash,
            },
        }
    except (ValueError, TypeError, KeyError):
        # An unavailable latest original supplies no proof; never revive an old refusal.
        return None
