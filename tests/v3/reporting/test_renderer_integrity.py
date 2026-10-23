"""主体哈希可重算也不能把未批准或脱离审核材料的业务渲染成报告。"""

import hashlib
import json
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.forecast.aggregation_models import ForecastAggregate
from packages.core_v3.forecast.input_models import ForecastInputs
from packages.core_v3.forecast.plan_cost_models import PlanCostInputs
from packages.core_v3.forecast.plan_models import PlanBundle
from packages.core_v3.forecast.planner import build_plan
from packages.core_v3.reporting.renderer import render_report, render_snapshot
from packages.core_v3.reporting.snapshot_models import ResearchSnapshot, canonical_bytes
from packages.core_v3.reporting.storage import StoredReport
from packages.core_v3.research import stage_plan
from packages.core_v3.research.state_machine import JsonValue, ResearchStage

from ..research.test_forecast_support import ForecastHarness
from ..research.test_plan import plan_runner
from ..research.test_review_stage_support import ReviewBackend, ReviewHarness
from ..research.test_review_stage_support import plan_harness as plan_harness
from ..research.test_review_stage_support import review_harness as review_harness
from .test_renderer_support import Markup, stored_case


def terminal_snapshot(stored: StoredReport, report_id: str | None) -> ResearchSnapshot:
    body = stored.snapshot.body.model_dump(mode="json")
    body["run"]["stage"], body["run"]["state"] = "done", "published"
    if report_id is not None:
        body["run"]["checkpoint"]["report_id"] = report_id
    return ResearchSnapshot.model_validate_json(
        canonical_bytes(
            {
                "schema_version": 1,
                "body": body,
                "body_sha256": hashlib.sha256(canonical_bytes(body)).hexdigest(),
            }
        )
    )


@pytest.mark.parametrize("report_id_kind", ["correct", "wrong", "missing"])
async def test_terminal_snapshot_requires_self_bound_report_identity(
    review_harness: ReviewHarness,
    tmp_path: Path,
    report_id_kind: str,
) -> None:
    stored = await stored_case(review_harness, tmp_path)
    report_id = (
        stored.record.report_id
        if report_id_kind == "correct"
        else ("report-" + "0" * 64 if report_id_kind == "wrong" else None)
    )
    snapshot = terminal_snapshot(stored, report_id)
    if report_id_kind == "correct":
        parsed = Markup()
        parsed.feed(render_snapshot(snapshot))
        assert json.loads("".join(parsed.snapshot_text)) == snapshot.model_dump(mode="json")
        assert snapshot.body.run.stage is ResearchStage.DONE
    else:
        with pytest.raises(CoreError):
            render_snapshot(snapshot)


async def test_indexed_report_rejects_replacement_with_terminal_capture(
    review_harness: ReviewHarness,
    tmp_path: Path,
) -> None:
    stored = await stored_case(review_harness, tmp_path)
    snapshot = terminal_snapshot(stored, stored.record.report_id)
    raw = canonical_bytes(snapshot.model_dump(mode="json"))
    record = stored.record.model_copy(
        update={
            "snapshot_sha256": snapshot.body_sha256,
            "file_sha256": hashlib.sha256(raw).hexdigest(),
            "byte_length": len(raw),
        }
    )
    with pytest.raises(CoreError):
        render_report(replace(stored, record=record, snapshot=snapshot))


@pytest.mark.parametrize(
    "damage", ["revise", "missing_default", "plan", "evidence", "stage", "original"]
)
async def test_rehashed_but_unapproved_or_unbound_business_is_rejected(
    review_harness: ReviewHarness,
    tmp_path: Path,
    damage: str,
) -> None:
    stored = await stored_case(review_harness, tmp_path)
    body = stored.snapshot.body.model_dump(mode="json")
    run = cast(dict[str, JsonValue], body["run"])
    checkpoint = cast(dict[str, JsonValue], run["checkpoint"])
    plan = cast(dict[str, JsonValue], checkpoint["plan"])
    if damage == "revise":
        review = cast(dict[str, JsonValue], checkpoint["review"])
        finding: JsonValue = {
            "severity": "major",
            "message": "合成未解决问题",
            "evidence_source_ids": [],
        }
        review["verdict"], review["findings"] = "revise", [finding]
        original = cast(dict[str, JsonValue], review["original_response"])
        original["verdict"], original["findings"] = "revise", [finding]
    elif damage == "missing_default":
        del plan["expected_value"]
    elif damage == "plan":
        plan["reference_price"] = "123.4501"
    elif damage == "evidence":
        evidence = cast(dict[str, JsonValue], checkpoint["evidence"])
        item = cast(dict[str, JsonValue], cast(list[JsonValue], evidence["items"])[0])
        item["quote"] = "合成：该引文不在任何原件"
    elif damage == "stage":
        run["stage"], run["state"] = "done", "published"
    else:
        body["artifacts"] = []
    snapshot = ResearchSnapshot.model_validate_json(
        canonical_bytes(
            {
                "schema_version": 1,
                "body": body,
                "body_sha256": hashlib.sha256(canonical_bytes(body)).hexdigest(),
            }
        )
    )
    with pytest.raises(CoreError):
        render_snapshot(snapshot)


async def test_version_one_approval_still_renders_exact_original_snapshot(
    plan_harness: ForecastHarness,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def version_one(
        inputs: ForecastInputs,
        aggregate: ForecastAggregate,
        costs: PlanCostInputs,
        *,
        schema_version: object = 1,
    ) -> PlanBundle:
        return build_plan(inputs, aggregate, costs, schema_version=1)

    monkeypatch.setattr(stage_plan, "build_plan", version_one)
    await plan_harness.runner.run_until("r1", ResearchStage.FORECAST)
    await plan_runner(plan_harness.env, tmp_path).run_until("r1", ResearchStage.PLAN)
    harness = ReviewHarness(plan_harness, ReviewBackend(), tmp_path)
    stored = await stored_case(harness, tmp_path)
    parsed = Markup()
    parsed.feed(render_snapshot(stored.snapshot))
    original = stored.snapshot.model_dump(mode="json")
    assert original["body"]["run"]["checkpoint"]["plan"]["schema_version"] == 1
    assert json.loads("".join(parsed.snapshot_text)) == original
