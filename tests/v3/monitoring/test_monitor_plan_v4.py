from datetime import UTC, datetime, timedelta
from decimal import Decimal, localcontext
from pathlib import Path
from uuid import uuid4

from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.forecast.base_rate_models import DECIMAL_CONTEXT, HourlyCandle
from packages.core_v3.forecast.plan_models import PlanBundle
from packages.core_v3.monitoring.models import MonitorSpec, ReportReference, canonical
from packages.core_v3.monitoring.storage import MonitorStore
from packages.core_v3.monitoring.worker import MonitorWorker
from packages.core_v3.reporting.storage import ReportStore, StoredReport
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.state_machine import ResearchStage

from ..forecast.test_base_rate import candles
from ..reporting.test_renderer_support import stored_case
from ..research.test_long_chain_support import AS_OF, make_long_chain
from ..research.test_plan import plan_runner
from ..research.test_review_stage_support import ReviewBackend, ReviewHarness
from .test_checks import NOW
from .test_monitor_worker_support import Clock, Source


def variable_candles() -> tuple[HourlyCandle, ...]:
    epoch = datetime(1970, 1, 1, tzinfo=UTC)

    def price(at: datetime) -> str:
        hour = (at - epoch) // timedelta(hours=1)
        return "100" if ((hour + 3) // 4 - hour) % 2 == 0 else "101"

    result: list[HourlyCandle] = []
    for item in candles(800):
        opened, closed = price(item.open_at), price(item.close_at)
        high, low = max(opened, closed), min(opened, closed)
        result.append(
            HourlyCandle.model_validate(
                {
                    **item.model_dump(mode="python"),
                    "open": opened,
                    "high": high,
                    "low": low,
                    "close": closed,
                    "raw": (item.raw[0], opened, high, low, closed, *item.raw[5:]),
                }
            )
        )
    return tuple(result)


async def prepare_plan_monitor(
    feature_store: FeatureStore, db_path: Path, tmp_path: Path, cassette: CassetteStore
) -> tuple[MonitorStore, PlanBundle, StoredReport, Clock, MonitorSpec, str]:
    harness = await make_long_chain(
        feature_store, db_path, tmp_path, cassette, horizon="4h", hourly_candles=variable_candles()
    )
    await harness.runner.run_until("r1", ResearchStage.FORECAST)
    await plan_runner(harness.env, tmp_path).run_until("r1", ResearchStage.PLAN)
    review = ReviewHarness(harness, ReviewBackend(), tmp_path)
    report = await stored_case(review, tmp_path)
    plan = PlanBundle.model_validate_json(canonical(report.snapshot.body.run.checkpoint["plan"]))
    assert plan.schema_version == 4 and plan.long.trigger is not None
    assert plan.activation is not None and plan.activation.execution_authorized is False
    reports = ReportStore(db_path, tmp_path / "html-reports")
    clock = Clock(AS_OF + timedelta(seconds=1))
    store = MonitorStore(
        db_path, artifacts=harness.env.artifacts, reports=reports, clock=clock.read
    )
    monitor_id = str(uuid4())
    spec = MonitorSpec.model_validate(
        {
            "label": "已发布候选碰价观察",
            "origin": "report_plan",
            "symbol": plan.symbol,
            "horizon": plan.horizon,
            "source_report": ReportReference.from_report(report),
            "condition": {"kind": "plan_trigger", "side": "long", "trigger": plan.long.trigger},
        }
    )
    store.create(monitor_id, spec, command_id=str(uuid4()))
    return store, plan, report, clock, spec, monitor_id


async def test_real_published_v4_plan_hit_never_activates_or_authorizes_execution(
    feature_store: FeatureStore, db_path: Path, tmp_path: Path, cassette: CassetteStore
) -> None:
    store, plan, report, clock, spec, monitor_id = await prepare_plan_monitor(
        feature_store, db_path, tmp_path, cassette
    )
    reports = store.reports
    assert reports is not None and plan.long.trigger is not None
    tick = AS_OF.replace(second=0, microsecond=0) + timedelta(minutes=1)
    minute = int((tick - NOW).total_seconds() // 60)
    with localcontext(DECIMAL_CONTEXT):
        price = str(
            (Decimal(plan.long.trigger.lower_price) + Decimal(plan.long.trigger.upper_price)) / 2
        )
    source = Source(store, {minute: price})
    clock.now = tick + timedelta(seconds=5)
    result = await MonitorWorker(store, source, clock=clock.read).tick_once(tick)
    assert result.committed == 1
    assert store.read_logs(monitor_id)[0].evaluation.result == "match"
    unchanged = reports.get_published(report.record.report_id)
    assert unchanged == report
    assert unchanged is not None
    after = PlanBundle.model_validate_json(
        canonical(unchanged.snapshot.body.run.checkpoint["plan"])
    )
    assert after.activation is not None and after.activation.state == "unactivated"
    assert after.activation.execution_authorized is False
    assert all(side.price_trigger_authorizes is False for side in after.activation.sides)
    assert store.pending_actions() == ()
    second_id = str(uuid4())
    store.create(second_id, spec, command_id=str(uuid4()))
    original = reports.directory / (report.record.snapshot_sha256 + ".json")
    unavailable = original.with_suffix(".unavailable")
    original.rename(unavailable)
    try:
        source.prices[minute + 1] = price
        clock.now = tick + timedelta(minutes=1, seconds=5)
        await MonitorWorker(store, source, clock=clock.read).tick_once(tick + timedelta(minutes=1))
        missing = store.read_logs(second_id)
        assert len(missing) == 1 and missing[0].evaluation.result == "unknown"
        assert missing[0].evaluation.reason == "source_report_unavailable"
    finally:
        unavailable.rename(original)
