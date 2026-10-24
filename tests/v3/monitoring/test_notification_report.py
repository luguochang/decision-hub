from datetime import timedelta
from decimal import Decimal, localcontext
from pathlib import Path
from uuid import uuid4

from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.forecast.base_rate_models import DECIMAL_CONTEXT
from packages.core_v3.monitoring.models import MonitorSpec
from packages.core_v3.monitoring.notification_storage import NotificationStore
from packages.core_v3.monitoring.worker import MonitorWorker
from packages.core_v3.research.cassette import CassetteStore

from ..research.test_long_chain_support import AS_OF
from .test_checks import NOW
from .test_monitor_plan_v4 import prepare_plan_monitor
from .test_monitor_worker_support import Source


async def test_real_published_v4_trigger_notification_preserves_report_and_never_grants_execution(
    feature_store: FeatureStore,
    db_path: Path,
    tmp_path: Path,
    cassette: CassetteStore,
) -> None:
    store, plan, report, clock, spec, _monitor_id = await prepare_plan_monitor(
        feature_store, db_path, tmp_path, cassette
    )
    notifications = ({"channel": "webhook", "profile_id": "explicit", "profile_revision": 1},)
    notified = MonitorSpec.model_validate(
        {**spec.model_dump(mode="python"), "notifications": notifications}
    )
    store.create(str(uuid4()), notified, command_id=str(uuid4()))
    assert plan.long.trigger is not None
    with localcontext(DECIMAL_CONTEXT):
        price = str(
            (Decimal(plan.long.trigger.lower_price) + Decimal(plan.long.trigger.upper_price)) / 2
        )
    tick = AS_OF.replace(second=0, microsecond=0) + timedelta(minutes=1)
    minute = int((tick - NOW).total_seconds() // 60)
    clock.now = tick + timedelta(seconds=5)
    await MonitorWorker(store, Source(store, {minute: price}), clock=clock.read).tick_once(tick)
    action = next(action for action in store.pending_actions() if action.kind == "notification")
    intent = NotificationStore(store, pc_origin="http://localhost:8051").prepare(action.action_id)
    assert intent.revision.spec.source_report == spec.source_report
    assert (
        report.record.report_id in intent.text
        and "未激活" in intent.text
        and "不授予执行许可" in intent.text
    )
    assert (
        store.reports is not None and store.reports.get_published(report.record.report_id) == report
    )
