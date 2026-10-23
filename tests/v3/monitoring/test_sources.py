from pathlib import Path
from uuid import uuid4

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.forecast.plan_models import PlanBundle
from packages.core_v3.monitoring.models import MonitorSpec, ReportReference, canonical
from packages.core_v3.monitoring.storage import MonitorStore
from packages.core_v3.reporting.storage import StoredReport
from packages.core_v3.research.artifacts import ArtifactStore

from ..reporting.test_report_storage_support import ReportFixture
from ..reporting.test_report_storage_support import candidate as candidate
from ..reporting.test_report_storage_support import plan_harness as plan_harness
from ..reporting.test_report_storage_support import review_harness as review_harness
from .test_models import manual_spec


def report_monitor(candidate: ReportFixture, tmp_path: Path) -> tuple[MonitorStore, StoredReport]:
    report = candidate.store.put(candidate.identity, candidate.snapshot)
    artifacts = ArtifactStore(candidate.store.db_path, tmp_path / "monitor-artifacts")
    return MonitorStore(artifacts.db_path, artifacts=artifacts, reports=candidate.store), report


def source_spec(report: StoredReport) -> MonitorSpec:
    return MonitorSpec.model_validate(
        {
            **manual_spec(),
            "symbol": report.record.identity.symbol,
            "horizon": report.record.identity.horizon,
            "source_report": ReportReference.from_report(report),
        }
    )


async def test_hidden_candidate_and_wrong_report_hash_cannot_be_monitor_source(
    candidate: ReportFixture,
    tmp_path: Path,
) -> None:
    store, report = report_monitor(candidate, tmp_path)
    spec = source_spec(report)
    with pytest.raises(CoreError):
        store.create(str(uuid4()), spec, command_id=str(uuid4()))
    candidate.publish()
    altered = ReportReference.from_report(report).model_copy(update={"file_sha256": "a" * 64})
    with pytest.raises(CoreError):
        store.create(
            str(uuid4()),
            spec.model_copy(update={"source_report": altered}),
            command_id=str(uuid4()),
        )
    created = store.create(str(uuid4()), spec, command_id=str(uuid4()))
    assert created.spec.source_report == ReportReference.from_report(report)


async def test_plan_condition_must_match_published_side_and_disable_needs_no_report_read(
    candidate: ReportFixture,
    tmp_path: Path,
) -> None:
    store, report = report_monitor(candidate, tmp_path)
    candidate.publish()
    plan = PlanBundle.model_validate_json(canonical(report.snapshot.body.run.checkpoint["plan"]))
    assert plan.long.trigger is None
    from packages.core_v3.forecast.plan_models import PriceTimeTrigger

    forged = PriceTimeTrigger(
        valid_from=plan.as_of,
        expires_at=plan.target_end,
        lower_price="120",
        upper_price="130",
        lower_inclusive=True,
        upper_inclusive=True,
    )
    spec = MonitorSpec.model_validate(
        {
            **source_spec(report).model_dump(mode="python"),
            "origin": "report_plan",
            "condition": {"kind": "plan_trigger", "side": "long", "trigger": forged},
        }
    )
    with pytest.raises(CoreError):
        store.create(str(uuid4()), spec, command_id=str(uuid4()))
    spec = source_spec(report)
    monitor_id, command_id = str(uuid4()), str(uuid4())
    first = store.create(monitor_id, spec, command_id=command_id)
    original = candidate.store.directory / (report.record.snapshot_sha256 + ".json")
    original.rename(original.with_suffix(".unavailable"))
    assert store.create(monitor_id, spec, command_id=command_id) == first
    disabled = store.disable(
        monitor_id, expected_revision=1, expected_generation=1, command_id=str(uuid4())
    )
    assert disabled.spec.enabled is False
