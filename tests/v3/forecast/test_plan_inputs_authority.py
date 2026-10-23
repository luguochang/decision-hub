"""权威阶段及不可变 attempt 链约束回滚、并发改变和未完成预测。"""

import sqlite3
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from typing import cast

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.forecast.plan_inputs import load_plan_inputs
from packages.core_v3.research.dsh_events import DshTurnResult
from packages.core_v3.research.dsh_outcomes import ReplayDshSession
from packages.core_v3.research.dsh_session import PromptIntent
from packages.core_v3.research.state_machine import JsonValue, ResearchStage

from ..research.test_forecast_support import ForecastHarness
from ..research.test_model_turn_support import SimulatedCrash
from .test_plan_inputs_support import plan_harness as plan_harness


async def test_incomplete_forecast_owner_cannot_be_promoted_to_plan_by_business_checkpoint(
    plan_harness: ForecastHarness,
    tmp_path: Path,
) -> None:
    value, env = plan_harness, plan_harness.env
    value.backend.crash_second = True
    with pytest.raises(SimulatedCrash):
        await value.runner.run_until("r1", ResearchStage.FORECAST)
    interrupted = env.runs.get_run("r1")
    assert interrupted is not None
    promoted = env.runs.transition(
        "r1", ResearchStage.PLAN, interrupted.checkpoint, interrupted.version
    )
    with pytest.raises(CoreError) as caught:
        await load_plan_inputs(
            promoted,
            env.features,
            env.artifacts,
            env.cassettes,
            env.executions,
            workspace_path=tmp_path,
            session_logs=env.logs,
        )
    assert caught.value.context["reason"] == "plan_forecast_not_completed"


@pytest.mark.parametrize("damage", ["cycle", "other_stage", "old_round"])
async def test_forecast_owner_must_have_a_real_same_stage_current_round_chain(
    plan_harness: ForecastHarness,
    tmp_path: Path,
    damage: str,
) -> None:
    value, env = plan_harness, plan_harness.env
    run = await value.runner.run_until("r1", ResearchStage.FORECAST)
    owner = env.executions.latest_attempt("r1", ResearchStage.FORECAST)
    evidence_owner = env.executions.latest_attempt("r1", ResearchStage.EVIDENCE)
    assert owner is not None and evidence_owner is not None
    if damage == "old_round":
        old = deepcopy(run.checkpoint)
        for stage in (ResearchStage.REVIEW, ResearchStage.EVIDENCE, ResearchStage.FORECAST):
            run = env.runs.transition("r1", stage, run.checkpoint, run.version)
        run = await value.runner.run_until("r1", ResearchStage.FORECAST)
        run = env.runs.save_checkpoint("r1", old, run.version)
    else:
        parent = owner.attempt_id if damage == "cycle" else evidence_owner.attempt_id
        with closing(sqlite3.connect(env.runs.db_path)) as db, db:
            db.execute("DROP TRIGGER research_attempts_freeze_identity")
            db.execute(
                "UPDATE research_stage_attempts SET previous_attempt_id=? WHERE attempt_id=?",
                (parent, owner.attempt_id),
            )
    with pytest.raises(CoreError) as caught:
        await load_plan_inputs(
            run,
            env.features,
            env.artifacts,
            env.cassettes,
            env.executions,
            workspace_path=tmp_path,
            session_logs=env.logs,
        )
    assert (
        caught.value.context["reason"]
        == {
            "cycle": "plan_forecast_attempt_cycle",
            "other_stage": "plan_forecast_owner_mismatch",
            "old_round": "plan_forecast_round_mismatch",
        }[damage]
    )


async def test_cost_index_change_during_await_cannot_return_old_authorized_inputs(
    plan_harness: ForecastHarness,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    value, env = plan_harness, plan_harness.env
    run = await value.runner.run_until("r1", ResearchStage.FORECAST)
    original = ReplayDshSession.complete
    changed = False

    async def concurrent_update(
        self: ReplayDshSession,
        intent: PromptIntent,
        *,
        send: bool,
        timeout: float = 900,
    ) -> DshTurnResult:
        nonlocal changed
        result = await original(self, intent, send=send, timeout=timeout)
        if not changed:
            current = env.runs.get_run("r1")
            assert current is not None
            checkpoint = deepcopy(current.checkpoint)
            cast(dict[str, JsonValue], checkpoint["plan_cost_inputs"])["manifest_sha256"] = "0" * 64
            env.runs.save_checkpoint("r1", checkpoint, current.version)
            changed = True
        return result

    monkeypatch.setattr(ReplayDshSession, "complete", concurrent_update)
    with pytest.raises(CoreError) as caught:
        await load_plan_inputs(
            run,
            env.features,
            env.artifacts,
            env.cassettes,
            env.executions,
            workspace_path=tmp_path,
            session_logs=env.logs,
        )
    assert caught.value.context["reason"] == "plan_upstream_checkpoint_changed"


async def test_current_cost_reference_tampering_is_rejected_not_used_as_a_new_policy(
    plan_harness: ForecastHarness,
    tmp_path: Path,
) -> None:
    value, env = plan_harness, plan_harness.env
    run = await value.runner.run_until("r1", ResearchStage.FORECAST)
    checkpoint = deepcopy(run.checkpoint)
    cast(dict[str, JsonValue], checkpoint["plan_cost_inputs"])["policy_observation_id"] = "0" * 64
    changed = env.runs.save_checkpoint("r1", checkpoint, run.version)
    with pytest.raises(CoreError):
        await load_plan_inputs(
            changed,
            env.features,
            env.artifacts,
            env.cassettes,
            env.executions,
            workspace_path=tmp_path,
            session_logs=env.logs,
        )
    assert "plan" not in changed.checkpoint and len(value.backend.prompts) == 3
