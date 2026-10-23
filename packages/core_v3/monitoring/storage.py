"""命令幂等、修订追加与CAS投影；不启动监控或发起任何副作用。"""

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from packages.core_v3.monitoring.models import (
    MonitorRevision,
    MonitorSpec,
    MonitorView,
    PlanInvalidationCondition,
    PlanTrigger,
    ReportReference,
    uuid_text,
)
from packages.core_v3.monitoring.persistence import connection, mismatch
from packages.core_v3.monitoring.records import (
    ActionEvent,
    ActionState,
    CheckCommit,
    ConditionEvaluation,
    ConditionLog,
    MonitorAction,
)
from packages.core_v3.monitoring.repository import load_revision, load_view
from packages.core_v3.monitoring.schema import SCHEMA_STATEMENTS
from packages.core_v3.reporting.storage import ReportStore
from packages.core_v3.research.artifacts import ArtifactStore


class MonitorStore:
    def list_active(self) -> tuple[MonitorView, ...]:
        from packages.core_v3.monitoring.queries import list_active

        return list_active(self)

    def latest_log(self, monitor_id: str) -> ConditionLog | None:
        from packages.core_v3.monitoring.queries import latest_log

        return latest_log(self, monitor_id)

    def get_check(self, monitor_id: str, revision: int, tick_at: datetime) -> CheckCommit | None:
        from packages.core_v3.monitoring.queries import get_check

        return get_check(self, monitor_id, revision, tick_at)

    def record_check(
        self,
        monitor_id: str,
        *,
        revision: int,
        generation: int,
        tick_at: datetime,
        evaluation: ConditionEvaluation,
    ) -> CheckCommit:
        from packages.core_v3.monitoring.checks import record_check

        return record_check(
            self,
            monitor_id,
            revision=revision,
            generation=generation,
            tick_at=tick_at,
            evaluation=evaluation,
        )

    def pending_actions(self) -> tuple[MonitorAction, ...]:
        from packages.core_v3.monitoring.outbox import pending_actions

        return pending_actions(self)

    def read_logs(self, monitor_id: str) -> tuple[ConditionLog, ...]:
        from packages.core_v3.monitoring.checks import read_logs

        return read_logs(self, monitor_id)

    def action_events(self, action_id: str) -> tuple[ActionEvent, ...]:
        from packages.core_v3.monitoring.outbox import read_events

        return read_events(self, action_id)

    def append_action_event(
        self,
        action_id: str,
        *,
        expected_seq: int,
        state: ActionState,
        owner: str | None,
        reason: str | None = None,
        receipt_sha256: str | None = None,
    ) -> ActionEvent:
        from packages.core_v3.monitoring.outbox import append_event

        return append_event(
            self,
            action_id,
            expected_seq=expected_seq,
            state=state,
            owner=owner,
            reason=reason,
            receipt_sha256=receipt_sha256,
        )

    def __init__(
        self,
        db_path: Path,
        *,
        artifacts: ArtifactStore,
        reports: ReportStore | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.db_path = db_path.resolve()
        if artifacts.db_path != self.db_path or (
            reports is not None and reports.db_path != self.db_path
        ):
            raise ValueError("监控、原件与报告必须使用同一显式数据库。")
        self.artifacts, self.reports, self.clock = artifacts, reports, clock
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with connection(self.db_path) as db:
            db.execute("PRAGMA journal_mode=WAL")
            for statement in SCHEMA_STATEMENTS:
                db.execute(statement)

    def validate_source(self, spec: MonitorSpec) -> None:
        source = spec.source_report
        if source is None:
            return
        report = None if self.reports is None else self.reports.get_published(source.report_id)
        if report is None or source != ReportReference.from_report(report):
            raise mismatch("monitor_source_report_not_published_or_mismatched")
        condition = spec.condition
        if isinstance(condition, (PlanTrigger, PlanInvalidationCondition)):
            from packages.core_v3.forecast.plan_models import PlanBundle
            from packages.core_v3.monitoring.models import canonical

            plan = PlanBundle.model_validate_json(
                canonical(report.snapshot.body.run.checkpoint["plan"])
            )
            side = plan.long if condition.side == "long" else plan.short
            if isinstance(condition, PlanTrigger) and condition.trigger != side.trigger:
                raise mismatch("monitor_plan_trigger_mismatch")
            if (
                isinstance(condition, PlanInvalidationCondition)
                and condition.invalidation != side.invalidation
            ):
                raise mismatch("monitor_plan_invalidation_mismatch")

    def create(self, monitor_id: str, spec: MonitorSpec, *, command_id: str) -> MonitorRevision:
        from packages.core_v3.monitoring.commands import apply_command

        return apply_command(self, monitor_id, spec, command_id, "create", 0, 0)

    def revise(
        self,
        monitor_id: str,
        spec: MonitorSpec,
        *,
        expected_revision: int,
        expected_generation: int,
        command_id: str,
    ) -> MonitorRevision:
        from packages.core_v3.monitoring.commands import apply_command

        return apply_command(
            self, monitor_id, spec, command_id, "revise", expected_revision, expected_generation
        )

    def disable(
        self, monitor_id: str, *, expected_revision: int, expected_generation: int, command_id: str
    ) -> MonitorRevision:
        from packages.core_v3.monitoring.commands import disable

        return disable(
            self,
            monitor_id,
            expected_revision=expected_revision,
            expected_generation=expected_generation,
            command_id=command_id,
        )

    def get(self, monitor_id: str) -> MonitorView | None:
        with connection(self.db_path) as db:
            return load_view(db, uuid_text(monitor_id))

    def get_revision(self, monitor_id: str, revision: int) -> MonitorRevision | None:
        with connection(self.db_path) as db:
            return load_revision(db, uuid_text(monitor_id), revision)

    def list(self) -> tuple[MonitorView, ...]:
        with connection(self.db_path) as db:
            ids = [
                row[0]
                for row in db.execute(
                    "SELECT monitor_id FROM monitors ORDER BY created_at,monitor_id"
                )
            ]
            return tuple(view for value in ids if (view := load_view(db, value)) is not None)
