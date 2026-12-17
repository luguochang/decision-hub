"""有界页面查询与原件核验；不建立数据库或推进领域状态。"""

import base64
import json
from typing import Literal

from pydantic import TypeAdapter

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.plan_models import PlanBundle
from packages.core_v3.monitoring.models import (
    MonitorModel,
    MonitorRevision,
    PlanInvalidationCondition,
    PlanTrigger,
    ReportReference,
    canonical,
    uuid_text,
)
from packages.core_v3.monitoring.notification_storage import NotificationStore
from packages.core_v3.monitoring.persistence import decoded, invalid, mismatch
from packages.core_v3.monitoring.read_capture import (
    capture_actions,
    capture_view,
    check_trigger_parent,
    logs,
    read_connection,
)
from packages.core_v3.monitoring.read_effects import action_detail
from packages.core_v3.monitoring.read_models import (
    MonitorDetail,
    MonitorHistory,
    MonitorPage,
    MonitorSummary,
    MonitorTemplate,
)
from packages.core_v3.monitoring.records import ConditionLog, MonitorTrigger
from packages.core_v3.monitoring.repository import load_view
from packages.core_v3.monitoring.storage import MonitorStore
from packages.core_v3.reporting.storage import ReportStore
from packages.core_v3.research.request_queue import RequestStore
from packages.core_v3.research.state_machine import ResearchStore


def checked_limit(value: int) -> int:
    if type(value) is not int or not 1 <= value <= 100:
        raise invalid("monitor_page_limit_invalid")
    return value


def decode_cursor(cursor: str | None) -> tuple[str, str]:
    if cursor is None:
        return "", ""
    try:
        if len(cursor) > 1024:
            raise ValueError("游标过长。")
        value = TypeAdapter(tuple[str, str]).validate_json(
            base64.b64decode(cursor, altchars=b"-_", validate=True), strict=True
        )
        return value[0], uuid_text(value[1])
    except (ValueError, UnicodeError):
        raise invalid("monitor_cursor_invalid") from None


class MonitorReadQueries:
    def __init__(
        self,
        monitors: MonitorStore,
        *,
        notifications: NotificationStore | None = None,
        reports: ReportStore | None = None,
        requests: RequestStore | None = None,
        runs: ResearchStore | None = None,
    ) -> None:
        self.monitors, self.notifications = monitors, notifications
        self.db_path = monitors.db_path
        self.reports = reports or monitors.reports
        if any(
            store is not None and store.db_path != self.db_path
            for store in (notifications, self.reports, requests, runs)
        ):
            raise ValueError("监控读取依赖必须位于同一数据库。")

    def list_page(self, *, cursor: str | None = None, limit: int = 50) -> MonitorPage:
        after, after_id = decode_cursor(cursor)
        with read_connection(self.db_path) as db:
            rows = db.execute(
                "SELECT monitor_id,created_at FROM monitors WHERE (created_at,monitor_id)>(?,?) "
                "ORDER BY created_at,monitor_id LIMIT ?",
                (after, after_id, checked_limit(limit) + 1),
            ).fetchall()
            items: list[MonitorSummary] = []
            for row in rows[:limit]:
                view = load_view(db, row["monitor_id"])
                if view is None:
                    raise mismatch("monitor_projection_missing")
                log_row = db.execute(
                    "SELECT * FROM condition_logs WHERE monitor_id=? AND revision=? "
                    "ORDER BY sequence DESC LIMIT 1",
                    (view.revision.monitor_id, view.revision.revision),
                ).fetchone()
                items.append(
                    MonitorSummary(
                        view=view,
                        latest_check=None if log_row is None else decoded(ConditionLog, log_row),
                    )
                )
        next_cursor = (
            None
            if len(rows) <= limit
            else base64.urlsafe_b64encode(
                json.dumps([rows[limit - 1]["created_at"], rows[limit - 1]["monitor_id"]]).encode()
            ).decode()
        )
        return MonitorPage(
            items=tuple(items), next_cursor=next_cursor, observed_at=self.monitors.clock()
        )

    def command(self, command_id: str) -> MonitorRevision | None:
        with read_connection(self.db_path) as db:
            row = db.execute(
                "SELECT * FROM monitor_revisions WHERE command_id=?", (uuid_text(command_id),)
            ).fetchone()
            return None if row is None else decoded(MonitorRevision, row)

    def _verify_log(self, log: ConditionLog) -> None:
        for ref in log.evaluation.observations:
            actual = self.monitors.artifacts.get_observation(ref.observation_id)
            if actual is None or (actual.content_sha256, actual.source_id, actual.known_at) != (
                ref.content_sha256,
                ref.source_id,
                ref.known_at,
            ):
                raise mismatch("monitor_observation_mismatch")
            self.monitors.artifacts.read(actual.content_sha256)

    def detail(self, monitor_id: str) -> MonitorDetail | None:
        with read_connection(self.db_path) as db:
            view, history = capture_view(db, uuid_text(monitor_id))
            if view is None:
                return None
            captured = capture_actions(db, monitor_id, history)
            total_actions = db.execute(
                "SELECT COUNT(*) FROM monitor_outbox a JOIN monitor_triggers t "
                "ON t.trigger_id=a.trigger_id WHERE t.monitor_id=?",
                (monitor_id,),
            ).fetchone()[0]
            row = db.execute(
                "SELECT * FROM monitor_triggers WHERE monitor_id=? AND revision=?",
                (monitor_id, view.revision.revision),
            ).fetchone()
            trigger = None if row is None else decoded(MonitorTrigger, row)
        latest = next(
            (log for log in reversed(history) if log.revision == view.revision.revision), None
        )
        if trigger is not None:
            trigger_log = next(
                (log for log in history if log.sequence == trigger.log_sequence), None
            )
            if trigger_log is None:
                raise mismatch("monitor_trigger_log_missing")
            check_trigger_parent(view.revision, trigger, trigger_log)
        if (view.status == "triggered") != (trigger is not None) or (
            view.status == "expired" and (latest is None or latest.evaluation.result != "expired")
        ):
            raise mismatch("monitor_status_fact_mismatch")
        if latest is not None:
            self._verify_log(latest)
        for action in captured:
            self._verify_log(action.log)
        source_state, source_reason = self._source_state(view.revision)
        return MonitorDetail(
            view=view,
            latest_check=latest,
            trigger=trigger,
            source_state=source_state,
            source_reason=source_reason,
            actions_truncated=total_actions > len(captured),
            actions=tuple(
                action_detail(
                    self.monitors,
                    item,
                    notifications_enabled=self.notifications is not None,
                    reports=self.reports,
                )
                for item in captured
            ),
            observed_at=MonitorModel.utc_clock(self.monitors.clock()),
        )

    def _source_state(
        self, revision: MonitorRevision
    ) -> tuple[
        Literal["none", "verified", "unavailable"], Literal["source_report_unavailable"] | None
    ]:
        if revision.spec.source_report is None:
            return "none", None
        try:
            self.monitors.validate_source(revision.spec)
        except (CoreError, ValueError):
            return "unavailable", "source_report_unavailable"
        return "verified", None

    def history(
        self, monitor_id: str, *, before_sequence: int | None = None, limit: int = 50
    ) -> MonitorHistory:
        uuid_text(monitor_id)
        checked_limit(limit)
        if before_sequence is not None and (
            type(before_sequence) is not int or before_sequence < 0
        ):
            raise invalid("monitor_history_cursor_invalid")
        with read_connection(self.db_path) as db:
            if load_view(db, monitor_id) is None:
                raise CoreError(
                    ErrorCode.FEATURE_NOT_FOUND, "未找到监控。", reason="monitor_not_found"
                )
            history = logs(db, monitor_id)
            revisions = tuple(
                decoded(MonitorRevision, row)
                for row in db.execute(
                    "SELECT * FROM monitor_revisions WHERE monitor_id=? ORDER BY revision",
                    (monitor_id,),
                )
            )
        selected = [
            log
            for log in reversed(history)
            if before_sequence is None or log.sequence < before_sequence
        ]
        page = tuple(selected[:limit])
        for log in page:
            self._verify_log(log)
        return MonitorHistory(
            monitor_id=monitor_id,
            logs=page,
            revisions=revisions,
            next_before_sequence=page[-1].sequence if len(selected) > limit else None,
            observed_at=self.monitors.clock(),
        )

    def report_template(self, report_id: str, *, side: str, kind: str) -> MonitorTemplate:
        if side not in ("long", "short") or kind not in ("plan_trigger", "plan_invalidation"):
            raise invalid("monitor_template_condition_invalid")
        report = None if self.reports is None else self.reports.get_published(report_id)
        if report is None:
            raise CoreError(
                ErrorCode.FEATURE_NOT_FOUND,
                "未找到可用的已发布报告。",
                reason="monitor_report_not_found",
            )
        plan = PlanBundle.model_validate_json(
            canonical(report.snapshot.body.run.checkpoint["plan"])
        )
        chosen = plan.long if side == "long" else plan.short
        if kind == "plan_trigger":
            if chosen.trigger is None:
                raise invalid("monitor_plan_trigger_missing")
            condition = PlanTrigger(kind="plan_trigger", side=side, trigger=chosen.trigger)
        else:
            if chosen.invalidation is None:
                raise invalid("monitor_plan_invalidation_missing")
            condition = PlanInvalidationCondition(
                kind="plan_invalidation", side=side, invalidation=chosen.invalidation
            )
        return MonitorTemplate(
            source_report=ReportReference.from_report(report),
            symbol=plan.symbol,
            horizon=plan.horizon,
            condition=condition,
        )
