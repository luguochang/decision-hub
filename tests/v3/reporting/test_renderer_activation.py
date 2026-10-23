"""合成原生全链发布的v4候选，在无库情况下保留全部激活边界。"""

import json
from pathlib import Path

import pytest

from packages.core_v3.forecast.plan_models import PlanBundle
from packages.core_v3.reporting.renderer import render_report, render_snapshot
from packages.core_v3.reporting.snapshot_models import canonical_bytes

from ..research.test_review_stage_support import ReviewHarness
from ..research.test_review_stage_support import plan_harness as plan_harness
from ..research.test_review_stage_support import review_harness as review_harness
from .test_renderer_support import Markup, stored_case


async def test_unactivated_report_shows_both_sides_and_actual_entry_rechecks_without_db(
    review_harness: ReviewHarness,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stored = await stored_case(review_harness, tmp_path)
    plan = PlanBundle.model_validate_json(
        canonical_bytes(stored.snapshot.body.run.checkpoint["plan"])
    )
    assert plan.schema_version == 4
    activation = plan.activation
    assert activation is not None and activation.execution_authorized is False

    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("detached activation report opened database or network")

    monkeypatch.setattr("sqlite3.connect", forbidden)
    monkeypatch.setattr("socket.socket.connect", forbidden)
    html = render_snapshot(stored.snapshot)
    assert html == render_report(stored)
    for heading in (
        "未激活",
        "两侧激活前置条件",
        "继续观望",
        "解除与执行前置条件",
        "实际入场重核",
        "未核验",
        "研究限制",
        "执行阻断",
    ):
        assert heading in html
    for side in activation.sides:
        for item in (*side.continue_watch, *side.release_requirements):
            assert item.description in html
    for item in activation.recheck_requirements:
        assert item.description in html
    for factor in activation.unknown_factors:
        assert factor.requirement in html
    parsed = Markup()
    parsed.feed(html)
    assert parsed.scripts == [{"id": "report-snapshot", "type": "application/json"}]
    assert json.loads("".join(parsed.snapshot_text)) == stored.snapshot.model_dump(mode="json")
