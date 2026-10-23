"""观望来自完整合成原生主链，不靠其他说明中偶然出现观望二字。"""

import json
from html import escape
from pathlib import Path
from typing import cast

from packages.core_v3.reporting.renderer import render_report
from packages.core_v3.research.state_machine import JsonValue, ResearchStage

from ..research.test_forecast_support import ForecastHarness, ThreeViewBackend, make_harness
from ..research.test_plan import plan_runner
from ..research.test_review_stage_support import ReviewBackend, ReviewHarness
from ..research.test_review_stage_support import plan_harness as plan_harness
from .test_renderer_support import stored_case


class WatchBackend(ThreeViewBackend):
    async def rpc(
        self, method: str, request: dict[str, JsonValue], rpc_id: str
    ) -> dict[str, JsonValue]:
        result = await super().rpc(method, request, rpc_id)
        if method == "session/prompt":
            session = cast(str, request["sessionId"])
            event = cast(dict[str, JsonValue], self.history[session][-2]["event"])
            data = cast(dict[str, JsonValue], event["data"])
            data["message"] = {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(
                            {
                                "probabilities": {"up": 0.1, "down": 0.2, "neutral": 0.7},
                                "adjustment_reason": "合成观望验收：区间概率占优，不激活多空候选",
                                "evidence_source_ids": ["synthetic:0"],
                            },
                            ensure_ascii=False,
                        ),
                    }
                ]
            }
        return result


async def test_actual_watch_branch_renders_every_release_requirement(
    plan_harness: ForecastHarness, tmp_path: Path
) -> None:
    forecasting = make_harness(plan_harness.env, tmp_path, WatchBackend())
    await forecasting.runner.run_until("r1", ResearchStage.FORECAST)
    await plan_runner(forecasting.env, tmp_path).run_until("r1", ResearchStage.PLAN)
    stored = await stored_case(ReviewHarness(forecasting, ReviewBackend(), tmp_path), tmp_path)
    plan = cast(dict[str, JsonValue], stored.snapshot.body.run.checkpoint["plan"])
    assert plan["schema_version"] == 4
    assert plan["selected_side"] == "watch"
    html = render_report(stored)
    assert '<p class="decision">观望 · 未激活</p>' in html
    assert "解除条件（须全部满足）" in html
    conditions = cast(list[JsonValue], plan["release_conditions"])
    assert len(conditions) >= 6
    for condition in conditions:
        assert isinstance(condition, str) and escape(condition, quote=True) in html
