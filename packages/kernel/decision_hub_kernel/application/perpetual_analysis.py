"""Read-time summaries of frozen admissions, authenticated reports and scores."""

from __future__ import annotations

import json
import re
from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

from sqlalchemy.orm import Session

from ..persistence.db import RunRecord, StudyRecord
from .perpetual_forecast_basis import compare_probabilities
from .perpetual_research_binding import read_perpetual_admission_identity_in_session
from .provider_failure_visibility import read_provider_failure_in_session


@contextmanager
def _readonly(database: Any) -> Generator[Session]:
    # query_only belongs to the pooled connection, so restore it before release.
    with database.engine.connect() as connection:
        previous = int(connection.exec_driver_sql("PRAGMA query_only").scalar_one())
        try:
            connection.exec_driver_sql("PRAGMA query_only=ON")
            connection.exec_driver_sql("BEGIN")
            with Session(bind=connection, autoflush=False) as session:
                yield session
        finally:
            connection.rollback()
            connection.exec_driver_sql(f"PRAGMA query_only={previous}")
            connection.rollback()


def _reason_code(error: Exception) -> str:
    value = str(error)
    return value if re.fullmatch(r"[a-z][a-z0-9_]{0,159}", value) else type(error).__name__


def _baseline(admission: dict[str, Any]) -> list[dict[str, str]] | None:
    original = admission.get("direction_base_rate")
    if not original or original.get("status") != "available":
        return None
    window = original.get("window_90d")
    if not window or window.get("status") != "available":
        return None
    values: list[dict[str, str]] = window["probabilities"]
    compare_probabilities(values, None)
    return values


def _report_fields(report: dict[str, Any]) -> dict[str, Any]:
    artifact = report.get("artifact") or json.loads(report["artifact_json"])
    payload = report.get("payload") or json.loads(artifact["payload_json"])
    synthesis = payload["perpetual_synthesis"]["synthesis"]
    primary = synthesis.get("primary_v2", synthesis)
    publication = report.get("action_publication") or {}
    revision = publication.get("revision") if publication.get("status") == "available" else None
    selected = revision["selected_candidate"] if revision else None
    target = publication.get("target") if revision else None
    return dict(
        final_probabilities=primary["market_distribution"]["direction_distribution"]["probabilities"],
        action={"action": selected["action"], "target_side": selected["target_side"]}
        if selected else None,
        reason=artifact["summary"], valid_until=revision["valid_until"] if revision else None,
        gaps=primary.get("gaps", []),
        published_at=report.get("published_at"), forecast_as_of=primary.get("as_of"),
        forecast_window_start=target.get("window_start") if target else None,
        forecast_window_end=target.get("window_end") if target else None,
        publication_status=publication.get("status", "unavailable"),
    )


def _metadata(
    owner_id: str, run: RunRecord, instrument: str | None, horizon: str | None,
) -> dict[str, Any]:
    return dict(
        owner_id=owner_id, run_id=run.run_id, run_status=run.status,
        instrument_id=instrument, horizon=horizon, admission_ref=None,
        baseline_probabilities=None, final_probabilities=None,
        action=None, reason=None, valid_until=None, gaps=[], error_code=run.error_code,
        report_error=None, score=None, score_error=None,
        partition=None, published_at=None, forecast_as_of=None,
        forecast_window_start=None, forecast_window_end=None, publication_status=None,
    )


class PerpetualAnalysisQuery:
    def __init__(self, database: Any, reports: Any, results: Any) -> None:
        self.database, self.reports, self.results = database, reports, results

    def read(
        self, owner_id: str, run_id: str, *, metadata_only: bool = False,
    ) -> dict[str, Any]:
        with _readonly(self.database) as session:
            run = session.get(RunRecord, run_id)
            if run is None:
                raise LookupError("perpetual_analysis_run_missing")
            identity = read_perpetual_admission_identity_in_session(session, run_id)
            if identity is None:
                # These public ledger fields carry no owner-bound publication data.
                study = session.get(StudyRecord, run.study_id) if run.study_id else None
                result = _metadata(
                    owner_id, run, study.instrument if study else None,
                    study.horizon_scope if study else None,
                )
                result["gaps"] = ["未保存永续准入原件；永续方向概率及评分未知。"]
                if metadata_only:
                    result["read_scope"] = "metadata_only"
                return result
            admission, reference = identity
            if admission["owner_id"] != owner_id:
                raise PermissionError("perpetual_analysis_owner_mismatch")
            result = _metadata(
                owner_id, run, admission["partition"]["instrument_id"],
                admission["context"]["horizon"],
            )
            result.update(admission_ref=reference, partition=admission["partition"])
            failure_cause = read_provider_failure_in_session(session, run)
            if failure_cause is not None:
                result["failure_cause"] = failure_cause
            result["baseline_probabilities"] = _baseline(admission)
            if "positioning_conditional" in admission:
                from .perpetual_positioning_source import positioning_projection

                result["positioning"] = positioning_projection(admission["positioning_conditional"])
            if metadata_only:
                result["read_scope"] = "metadata_only"
                return result
            artifact_id = run.artifact_id
        if artifact_id is None:
            return result
        try:
            report = self.reports.read(owner_id, run_id)
            result.update(_report_fields(report))
        except PermissionError:
            raise
        except (ValueError, TypeError, KeyError, OSError) as exc:
            result["report_error"] = _reason_code(exc)
            return result
        try:
            result["score"] = self.results.read(owner_id, run_id)
        except PermissionError:
            raise
        except (ValueError, TypeError, KeyError, OSError) as exc:
            result["score_error"] = _reason_code(exc)
        return result
