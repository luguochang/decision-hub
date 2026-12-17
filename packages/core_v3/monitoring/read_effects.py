"""只对捕获到的通知/后继事实核验，不准备通知、补状态或分派研究。"""

from packages.core_v3.monitoring.notification_delivery import verify_notification_receipt
from packages.core_v3.monitoring.notification_receipts import TransportReceipt
from packages.core_v3.monitoring.persistence import mismatch
from packages.core_v3.monitoring.read_capture import CapturedAction
from packages.core_v3.monitoring.read_models import ActionDetail, NotificationSummary
from packages.core_v3.monitoring.storage import MonitorStore
from packages.core_v3.reporting.storage import ReportStore


def notification_summary(
    store: MonitorStore, captured: CapturedAction, *, enabled: bool
) -> NotificationSummary:
    intent, facts = captured.intent, captured.facts
    if intent is None:
        return NotificationSummary(state="not_prepared" if enabled else "not_enabled")
    if (
        (intent.action, intent.revision, intent.trigger, intent.log)
        != (captured.action, captured.revision, captured.trigger, captured.log)
        or not facts
        or facts[0].state != "prepared"
    ):
        raise mismatch("monitor_notification_source_mismatch")
    retained = None
    for fact in facts:
        if fact.observed_at < intent.prepared_at:
            raise mismatch("monitor_notification_clock_invalid")
        if (
            fact.state in ("transport_accepted", "receiver_confirmed", "failed")
            and fact.receipt is None
        ):
            raise mismatch("monitor_notification_receipt_missing")
        if fact.receipt is not None:
            receipt = verify_notification_receipt(store.artifacts, intent, fact.receipt)
            if (receipt.state, receipt.profile.sha256, receipt.profile.destination_sha256) != (
                fact.state,
                fact.profile_sha256,
                fact.destination_sha256,
            ):
                raise mismatch("monitor_notification_receipt_fact_mismatch")
            if isinstance(receipt, TransportReceipt):
                retained = receipt.full_original_retained
    return NotificationSummary(
        state=facts[-1].state,
        notification_id=intent.notification_id,
        prepared_at=intent.prepared_at,
        payload_sha256=intent.payload_sha256,
        facts=facts,
        full_original_retained=retained,
    )


def action_detail(
    store: MonitorStore,
    captured: CapturedAction,
    *,
    notifications_enabled: bool,
    reports: ReportStore | None,
) -> ActionDetail:
    action, followup = captured.action, captured.followup
    if (
        followup is not None
        and captured.events[-1].state == "acknowledged"
        and followup.status == "not_enqueued"
    ):
        raise mismatch("monitor_acknowledged_followup_missing")
    if followup is not None and followup.state == "published" and followup.stage == "done":
        candidate = captured.candidate_report_id
        stored = None if reports is None or candidate is None else reports.get_published(candidate)
        if stored is None or (
            stored.record.identity.run_id,
            stored.record.identity.symbol,
            stored.record.identity.horizon,
            stored.record.identity.as_of,
        ) != (followup.run_id, followup.symbol, followup.horizon, followup.as_of):
            raise mismatch("monitor_followup_report_unavailable_or_mismatched")
        followup = followup.model_copy(update={"report_id": stored.record.report_id})
    return ActionDetail(
        action=action,
        events=captured.events,
        followup=followup,
        notification=notification_summary(store, captured, enabled=notifications_enabled)
        if action.kind == "notification"
        else None,
    )
