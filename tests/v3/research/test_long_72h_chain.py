"""合成5400小时只验证72h完整业务链，不代表实际两年覆盖或真实研究。"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal, localcontext
from pathlib import Path
from unittest.mock import patch

import pytest

from packages.core_v3.feature_store.storage import Feature, FeatureStore
from packages.core_v3.forecast.base_rate_models import DECIMAL_CONTEXT, canonical_bytes
from packages.core_v3.forecast.inputs import load_forecast_inputs
from packages.core_v3.forecast.plan_models import PlanBundle
from packages.core_v3.reporting.renderer import render_report, render_snapshot
from packages.core_v3.reporting.snapshot_models import ResearchSnapshot
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.dsh_events import EventJournal, integer
from packages.core_v3.research.dsh_outcomes import ReplayDshSession
from packages.core_v3.research.evidence_models import EvidenceExecution
from packages.core_v3.research.model_turn_models import ModelTurnExecution
from packages.core_v3.research.prepared import PreparedInformationSet
from packages.core_v3.research.review_models import ReviewDecision
from packages.core_v3.research.state_machine import ResearchStage, ResearchState

from ..reporting.test_renderer_support import Markup, stored_case
from .test_forecast_support import ForecastHarness
from .test_long_72h_chain_support import synthetic_72h_candles
from .test_long_chain_support import AS_OF, make_long_chain
from .test_plan import plan_runner
from .test_review_stage_support import ReviewBackend, ReviewHarness


@pytest.fixture
async def chain_72h(
    feature_store: FeatureStore, db_path: Path, tmp_path: Path, cassette: CassetteStore
) -> ForecastHarness:
    return await make_long_chain(
        feature_store,
        db_path,
        tmp_path,
        cassette,
        horizon="72h",
        candle_count=5400,
        hourly_candles=synthetic_72h_candles(),
        extra_features=tuple(
            Feature(
                "funding_rate",
                "BTC-USDT-PERP",
                AS_OF - timedelta(seconds=1),
                {
                    "event_time": (AS_OF - timedelta(hours=hours)).isoformat(),
                    "funding_rate": "0.0001",
                },
                f"synthetic:funding-{hours}h",
            )
            for hours in (48, 73)
        ),
    )


async def test_72h_loader_keeps_own_training_version_target_and_full_hourly_window(
    chain_72h: ForecastHarness,
) -> None:
    env = chain_72h.env
    inputs = await load_forecast_inputs(
        env.run, env.features, env.artifacts, env.cassettes, env.executions, session_logs=env.logs
    )
    assert inputs.horizon == "72h" and inputs.target_end == AS_OF + timedelta(hours=72)
    assert inputs.base_rate.schema_version == 2 and inputs.base_rate.config.version == 2
    assert inputs.base_rate.config.window_days == 730 and inputs.base_rate.matched_count >= 60
    assert inputs.base_rate.config.minimum_matches == 60
    assert inputs.base_rate.counts["up"] > 0 and inputs.base_rate.counts["down"] > 0
    assert Decimal(inputs.base_rate.return_abs_quantiles["q50"]) > 0
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    assert all(
        (sample.anchor - epoch) % timedelta(hours=72) == timedelta(0)
        and sample.end - sample.anchor == timedelta(hours=72)
        and sample.end <= AS_OF
        and sample.known_at < AS_OF
        for sample in inputs.base_rate.samples
    )
    prepared = PreparedInformationSet.model_validate_json(
        canonical_bytes(env.run.checkpoint["prepared"])
    )
    hourly = [item for item in prepared.features if item.feature_type == "kline_1h"]
    expected_end = AS_OF.replace(minute=0, second=0, microsecond=0)
    assert {
        datetime.fromisoformat(str(item.data["event_time"])) + timedelta(hours=1) for item in hourly
    } == {expected_end - timedelta(hours=offset) for offset in range(72)}
    sources = {item.source_id for item in prepared.features}
    assert "synthetic:funding-48h" in sources and "synthetic:funding-73h" not in sources
    context = inputs.input_manifest["long_window"]
    assert isinstance(context, dict)
    assert context["crosses_utc_weekend"] is True
    assert context["calendar_coverage"] == "not_connected" and context["event_overlap"] == "unknown"
    assert context["liquidity"] == "not_measured" and context["weekend_impact"] == "unknown"


def verify_cost_clock(plan: PlanBundle) -> None:
    costs = plan.costs
    interval = costs.quote.next_funding_time - costs.quote.funding_time
    moment = costs.quote.funding_time
    settlements: list[datetime] = []
    while moment <= costs.target_end:
        if moment > costs.as_of:
            settlements.append(moment)
        moment += interval
    assert plan.funding.settlement_count == len(settlements)
    published = sum(
        costs.as_of < value <= costs.target_end
        for value in (costs.quote.funding_time, costs.quote.next_funding_time)
    )
    assert plan.funding.published_time_count == published
    assert plan.funding.projected_time_count == len(settlements) - published > 0
    with localcontext(DECIMAL_CONTEXT):
        for side, sign in ((plan.long, Decimal(1)), (plan.short, Decimal(-1))):
            for scenario in (side.stop_scenario, side.target_scenario):
                if scenario is None:
                    assert side.geometry_valid is False
                    continue
                ratio = Decimal(scenario.exit_price) / Decimal(side.entry_price)
                gross = sign * (ratio - 1)
                fee = (
                    Decimal(costs.policy.taker_entry_rate)
                    + Decimal(costs.policy.taker_exit_rate) * ratio
                )
                funding = sign * Decimal(costs.quote.funding_rate) * len(settlements)
                assert Decimal(scenario.net_return) == gross - fee - funding
                assert scenario.holding_until == costs.target_end


async def test_72h_five_native_sessions_publish_and_export_without_database(
    chain_72h: ForecastHarness, tmp_path: Path
) -> None:
    env = chain_72h.env
    await chain_72h.runner.run_until("r1", ResearchStage.FORECAST)
    await plan_runner(env, tmp_path).run_until("r1", ResearchStage.PLAN)
    review = ReviewHarness(chain_72h, ReviewBackend(), tmp_path)
    stored = await stored_case(review, tmp_path)
    run = env.runs.get_run("r1")
    assert (
        run is not None and run.state is ResearchState.PUBLISHED and run.stage is ResearchStage.DONE
    )
    checkpoint = stored.snapshot.body.run.checkpoint
    plan = PlanBundle.model_validate_json(canonical_bytes(checkpoint["plan"]))
    decision = ReviewDecision.model_validate_json(canonical_bytes(checkpoint["review"]))
    assert plan.schema_version == 3 and plan.horizon == decision.horizon == "72h"
    assert plan.target_end == plan.costs.target_end == AS_OF + timedelta(hours=72)
    assert plan.long.geometry_valid and plan.short.geometry_valid
    verify_cost_clock(plan)
    assert env.connection.calls.count("session/prompt") == 1
    assert len(chain_72h.backend.prompts) == 3 and len(review.backend.prompts) == 1
    assert len(stored.snapshot.body.session_logs) == 5
    await verify_native(chain_72h, stored.snapshot)
    html = render_report(stored)
    assert "72h 研究" in html and "72h绝对终点收益" in html
    assert "事件重叠未知" in html and "流动性未测量" in html
    markup = Markup()
    markup.feed(html)
    with patch("sqlite3.connect", side_effect=AssertionError("offline report opened DB")):
        detached = ResearchSnapshot.model_validate_json("".join(markup.snapshot_text))
        assert detached == stored.snapshot and render_snapshot(detached) == html


async def verify_native(chain: ForecastHarness, snapshot: ResearchSnapshot) -> None:
    checkpoint = snapshot.body.run.checkpoint
    evidence = EvidenceExecution.model_validate_json(
        canonical_bytes(checkpoint["evidence_execution"])
    )
    turns = checkpoint["model_turns"]
    assert isinstance(turns, dict)
    executions = [
        evidence,
        *(
            ModelTurnExecution.model_validate_json(canonical_bytes(value))
            for value in turns.values()
        ),
    ]
    sessions: set[str] = set()
    requests: set[str] = set()
    for execution in executions:
        result = await ReplayDshSession(chain.env.cassettes, execution.cassette_id).complete(
            execution.intent, send=execution.send
        )
        records = {entry.event_seq: entry.event for entry in chain.env.logs.read(result.session_id)}
        assert all(records[integer(event.get("seq"))] == event for event in result.events)
        journal = EventJournal()
        journal.add([{"type": "event", "event": event} for event in result.events])
        assert journal.completed(result.session_id, result.request_id, result.baseline) == result
        sessions.add(result.session_id)
        requests.add(result.request_id)
    assert len(sessions) == len(requests) == 5
    assert sessions == {item.session_id for item in snapshot.body.session_logs}
