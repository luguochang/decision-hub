"""24h原件经完整证明加载，不能靠修改检查点伪装4h结果。"""

from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.forecast.inputs import load_forecast_inputs
from packages.core_v3.forecast.plan_models import PlanBundle
from packages.core_v3.reporting.renderer import render_report, render_snapshot
from packages.core_v3.reporting.snapshot_models import ResearchSnapshot, canonical_bytes
from packages.core_v3.research.prepared import PreparedInformationSet
from packages.core_v3.research.review_bindings import make_review_binding
from packages.core_v3.research.review_inputs import load_review_inputs
from packages.core_v3.research.review_models import ReviewDecision
from packages.core_v3.research.state_machine import ResearchStage

from ..reporting.test_renderer_support import Markup, stored_case
from .test_forecast_support import ForecastHarness
from .test_long_chain_support import AS_OF
from .test_long_chain_support import long_chain as long_chain
from .test_plan import plan_runner
from .test_review_stage_support import ReviewBackend, ReviewHarness


async def test_24h_forecast_loader_freezes_own_target_and_long_window_context(
    long_chain: ForecastHarness,
) -> None:
    env = long_chain.env
    inputs = await load_forecast_inputs(
        env.run, env.features, env.artifacts, env.cassettes, env.executions, session_logs=env.logs
    )
    assert inputs.horizon == "24h" and inputs.target_end == AS_OF + timedelta(hours=24)
    assert inputs.base_rate.config.horizon_hours == 24
    prepared = PreparedInformationSet.model_validate_json(
        canonical_bytes(env.run.checkpoint["prepared"])
    )
    assert sum(item.feature_type == "kline_1h" for item in prepared.features) == 24
    assert len(prepared.features) < len(inputs.base_rate.samples)
    context = inputs.input_manifest["long_window"]
    assert isinstance(context, dict) and context["horizon"] == "24h"
    assert context["event_overlap"] == "unknown"
    assert context["calendar_coverage"] == "not_connected"
    complete = await long_chain.runner.run_until("r1", ResearchStage.FORECAST)
    assert complete.stage is ResearchStage.PLAN
    marker = complete.checkpoint["forecast_round"]
    assert isinstance(marker, dict) and marker["horizon"] == "24h"
    assert len(long_chain.backend.prompts) == 3


async def test_long_plan_cannot_bypass_actual_reference_and_sample_audit(
    long_chain: ForecastHarness, tmp_path: Path
) -> None:
    env = long_chain.env
    await long_chain.runner.run_until("r1", ResearchStage.FORECAST)
    run = await plan_runner(env, tmp_path).run_until("r1", ResearchStage.PLAN)
    inputs = await load_review_inputs(
        run,
        env.features,
        env.artifacts,
        env.cassettes,
        env.executions,
        workspace_path=tmp_path,
        session_logs=env.logs,
    )
    assert inputs.plan.schema_version == 3 and inputs.plan.horizon == "24h"
    assert inputs.audit_provenance is not None
    base = inputs.audit_provenance["base_rate"]
    assert isinstance(base, dict) and "24小时样本" in str(base["sample_inclusion"])
    assert "UTC每日锚" in str(base["sample_inclusion"])
    assert make_review_binding(inputs)["materials"]
    with pytest.raises(CoreError):
        make_review_binding(replace(inputs, audit_provenance=None))
    assert len(long_chain.backend.prompts) == 3


async def test_long_report_preserves_complete_native_chain_and_offline_unknown_disclosure(
    long_chain: ForecastHarness, tmp_path: Path
) -> None:
    env = long_chain.env
    await long_chain.runner.run_until("r1", ResearchStage.FORECAST)
    await plan_runner(env, tmp_path).run_until("r1", ResearchStage.PLAN)
    review = ReviewHarness(long_chain, ReviewBackend(), tmp_path)
    stored = await stored_case(review, tmp_path)
    snapshot = stored.snapshot
    checkpoint = snapshot.body.run.checkpoint
    plan = PlanBundle.model_validate_json(canonical_bytes(checkpoint["plan"]))
    decision = ReviewDecision.model_validate_json(canonical_bytes(checkpoint["review"]))
    assert plan.schema_version == 3 and decision.horizon == "24h"
    assert plan.target_end == AS_OF + timedelta(hours=24)
    assert plan.costs.target_end == plan.target_end
    assert len(snapshot.body.session_logs) == 5 and len(review.backend.prompts) == 1
    html = render_report(stored)
    assert "24h 研究" in html and "24h绝对终点收益" in html
    assert "事件重叠未知" in html and "流动性未测量" in html
    parsed = Markup()
    parsed.feed(html)
    with patch("sqlite3.connect", side_effect=AssertionError("offline renderer opened DB")):
        detached = ResearchSnapshot.model_validate_json("".join(parsed.snapshot_text))
        assert detached == snapshot and render_snapshot(detached) == html
    assert env.connection.calls.count("session/prompt") == 1
    assert len(long_chain.backend.prompts) == 3
