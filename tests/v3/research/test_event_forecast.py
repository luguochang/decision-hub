"""三视角联合估计必须绑定同一个事件目标，而非ordinary asof+H。"""

from pathlib import Path

from packages.core_v3.research.state_machine import ResearchStage
from tests.v3.research.test_event_research_harness import make_harness


async def test_three_native_event_views_rebuild_joint_math_and_unactivated_plan(
    tmp_path: Path,
) -> None:
    from packages.core_v3.research.event_research_forecast import (
        EventForecastStage,
        EventPlanStage,
        verify_event_forecast,
    )

    case = make_harness(tmp_path)
    case.runner.handlers.update(
        {
            ResearchStage.FORECAST: EventForecastStage(case.services),
            ResearchStage.PLAN: EventPlanStage(case.services),
        }
    )
    run = await case.runner.run_until("synthetic-event", ResearchStage.PLAN)
    proof = await verify_event_forecast(run, case.services)
    assert run.stage is ResearchStage.REVIEW
    assert proof.forecast.probabilities.model_dump() == {
        "up": "0.360000000000",
        "down": "0.290000000000",
        "neutral": "0.350000000000",
    }
    assert len({item.result.session_id for item in proof.proofs}) == 3
    assert len({item.result.request_id for item in proof.proofs}) == 3
    plan = run.checkpoint["event_plan"]["plan"]
    assert plan["state"] == "hold" and plan["execution_authorized"] is False
    assert all(item["selected_side"] == "watch" for item in plan["candidates"])
    assert case.backend.calls.count("session/prompt") == 4
