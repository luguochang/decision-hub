"""固定适配器批量离线回放，逐例保留全部登记结果与来源计数。"""

import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from packages.core_v3.errors import CoreError
from packages.core_v3.evaluation.replay_http import replay_http
from packages.core_v3.evaluation.replay_legacy import replay_legacy
from packages.core_v3.evaluation.replay_models import (
    CaseResult,
    Origin,
    OriginalRef,
    Outcome,
    ReplayCase,
    Status,
    SuiteResult,
)
from packages.core_v3.evaluation.replay_native import replay_native
from packages.core_v3.evaluation.replay_registration import (
    checked_registration,
    implementation_digest,
    load_model,
)
from packages.core_v3.evaluation.replay_reporting import aggregate, write_report
from packages.core_v3.evaluation.replay_store import problem, read_json, read_original


def _source_identity(root: Path, case: ReplayCase) -> str:
    if case.recording.adapter == "legacy_correlated":
        value = read_json(root, case.recording.run).get("run_id")
        if not isinstance(value, str):
            problem("operation_identity_missing", "corrupt")
        return value
    return case.recording.cassette_id


async def _replay(root: Path, case: ReplayCase) -> Outcome:
    if _source_identity(root, case) != case.operation_id:
        problem("operation_identity_mismatch")
    spec = case.recording
    refs = _recording_refs(case)
    for ref in refs:
        read_original(root, ref)
    if spec.adapter == "http":
        outcome = replay_http(root, spec)
    elif spec.adapter == "native":
        outcome = await replay_native(root, spec)
    else:
        outcome = replay_legacy(root, spec)
    for ref in refs:
        read_original(root, ref)
    return outcome


def _observations(case: ReplayCase) -> tuple[OriginalRef, ...]:
    spec = case.recording
    return (
        spec.observations
        if spec.adapter == "legacy_correlated"
        else tuple(pin.original for pin in spec.exchanges)
    )


def _recording_refs(case: ReplayCase) -> tuple[OriginalRef, ...]:
    spec = case.recording
    if spec.adapter == "legacy_correlated":
        return (
            spec.run,
            spec.link,
            spec.request,
            spec.prompts,
            *(item.original for item in spec.bindings),
            *spec.observations,
        )
    return (spec.database, *_observations(case))


def _verify_origin(ref: OriginalRef, case: ReplayCase, origin: Origin | None) -> None:
    if origin is None:
        return
    if origin.case_sha256 != ref.sha256:
        problem("audited_case_hash_changed")
    provenance = {
        "http": "http_recording",
        "native": "native_recording",
        "legacy_correlated": "request_correlated_unverified",
    }
    if origin.provenance != provenance[case.recording.adapter]:
        problem("audited_provenance_mismatch")
    if origin.recording_originals != _observations(case):
        problem("audited_original_coverage_mismatch")


async def _case_result(
    root: Path, ref: OriginalRef, origins: dict[str, Origin], seen: set[str]
) -> CaseResult:
    started = time.monotonic()
    case, observed, origin = None, None, None
    status: Status = "matched"
    reason = "recorded_outcome_matched"
    try:
        case = load_model(root, ref, ReplayCase)
        if case.operation_id in seen:
            problem("duplicate_registered_operation")
        seen.add(case.operation_id)
        origin = origins.get(case.operation_id)
        _verify_origin(ref, case, origin)
        observed = await _replay(root, case)
        if observed != case.expected:
            problem("expected_outcome_mismatch")
        read_original(root, ref)
    except CoreError as error:
        value = error.context.get("status")
        status = (
            cast(Status, value)
            if value in {"mismatched", "unavailable", "corrupt"}
            else "mismatched"
        )
        reason = str(error.context.get("reason", "cassette_verification_failed"))
    except FileNotFoundError:
        status, reason = "unavailable", "recording_source_missing"
    except (ValueError, UnicodeError, sqlite3.Error, OSError, RecursionError):
        status, reason = "corrupt", "recording_source_invalid"
    actual = (
        status == "matched"
        and case is not None
        and case.expected.kind == "error"
        and origin is not None
    )
    return CaseResult(
        case_id=case.case_id if case else ref.path,
        operation_id=case.operation_id if case else None,
        adapter=case.recording.adapter if case else None,
        status=status,
        reason=reason,
        expected=case.expected if case else None,
        observed=observed,
        audited_actual_failure=actual,
        source_stratum=origin.stratum if origin else None,
        source_provenance=origin.provenance if origin else None,
        elapsed_seconds=time.monotonic() - started,
    )


async def evaluate_suite(
    root: Path, registration_ref: OriginalRef, *, trusted_catalog_sha256: str, output: Path
) -> SuiteResult:
    registration, catalog = checked_registration(root, registration_ref, trusted_catalog_sha256)
    output.mkdir(parents=True, exist_ok=False)
    origins = {item.operation_id: item for item in catalog.origins}
    started, tick = datetime.now(UTC), time.monotonic()
    seen: set[str] = set()
    cases = tuple([await _case_result(root, ref, origins, seen) for ref in registration.cases])
    read_original(root, registration_ref)
    read_original(root, registration.origin_catalog)
    read_original(root, catalog.source_capture)
    if implementation_digest() != registration.implementation_sha256:
        problem("implementation_changed_during_evaluation")
    result = aggregate(
        registration,
        registration_ref.sha256,
        cases,
        started_at=started,
        finished_at=datetime.now(UTC),
        elapsed_seconds=time.monotonic() - tick,
    )
    write_report(output, result)
    return result
