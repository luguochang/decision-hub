"""真实临时主链和五会话原件，所有行情与模型事件均为显式合成样本。"""

import hashlib
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import pytest

from packages.core_v3.forecast.base_rate_inputs import BaseRateReference
from packages.core_v3.forecast.input_models import digest
from packages.core_v3.forecast.plan_cost_inputs import PlanCostReference
from packages.core_v3.reporting.report_models import PublicationIdentity
from packages.core_v3.reporting.snapshot import build_snapshot
from packages.core_v3.reporting.snapshot_models import ResearchSnapshot, canonical_bytes
from packages.core_v3.reporting.storage import ReportStore
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.review_inputs import load_review_inputs
from packages.core_v3.research.review_models import ReviewDecision
from packages.core_v3.research.state_machine import ResearchRun, ResearchStage, ResearchStore

from ..research.test_review_stage import review_runner
from ..research.test_review_stage_support import ReviewHarness
from ..research.test_review_stage_support import plan_harness as plan_harness
from ..research.test_review_stage_support import review_harness as review_harness


@dataclass(frozen=True)
class ReportFixture:
    store: ReportStore
    runs: ResearchStore
    executions: ExecutionStore
    run: ResearchRun
    identity: PublicationIdentity
    snapshot: ResearchSnapshot

    def publish(self) -> ResearchRun:
        attempt = self.executions.begin(self.run)
        return self.executions.complete(
            attempt.attempt_id,
            ResearchStage.DONE,
            {**self.run.checkpoint, "report_id": self.identity.report_id},
            self.run.version,
        )


@pytest.fixture
async def candidate(review_harness: ReviewHarness, tmp_path: Path) -> ReportFixture:
    value, env = review_harness, review_harness.forecast.env
    run = await review_runner(value).run_until("r1", ResearchStage.REVIEW)
    verified = await load_review_inputs(
        run,
        env.features,
        env.artifacts,
        env.cassettes,
        env.executions,
        workspace_path=tmp_path,
        session_logs=env.logs,
        expected_stage=ResearchStage.PUBLISH,
    )
    review = ReviewDecision.model_validate_json(canonical_bytes(run.checkpoint["review"]))
    base = BaseRateReference.model_validate_json(
        canonical_bytes(run.checkpoint["base_rate_inputs"])
    )
    costs = PlanCostReference.model_validate_json(
        canonical_bytes(run.checkpoint["plan_cost_inputs"])
    )
    observations = verified.parents.inputs.input_manifest["source_observation_ids"]
    assert isinstance(observations, list) and all(isinstance(item, str) for item in observations)
    identities = [str(item) for item in observations] + [
        base.artifact_observation_id,
        costs.artifact_observation_id,
        costs.policy_observation_id,
        costs.quote_observation_id,
    ]
    sessions = [
        verified.parents.inputs.evidence.session_id,
        *(view.session_id for view in verified.parents.forecast.views),
        review.session_id,
    ]
    snapshot = build_snapshot(
        run, env.artifacts, identities, session_logs=env.logs, session_ids=sessions
    )
    identity = PublicationIdentity(
        run_id=run.run_id,
        symbol=verified.plan.symbol,
        horizon=verified.plan.horizon,
        as_of=run.as_of,
        target_end=verified.plan.target_end,
        review_attempt_id=review.attempt_id,
        review_input_sha256=review.input_sha256,
        plan_sha256=digest(run.checkpoint["plan"]),
        review_sha256=digest(run.checkpoint["review"]),
    )
    return ReportFixture(
        ReportStore(env.runs.db_path, tmp_path / "reports"),
        env.runs,
        env.executions,
        run,
        identity,
        snapshot,
    )


def later(snapshot: ResearchSnapshot) -> ResearchSnapshot:
    body = snapshot.body.model_copy(
        update={"generated_at": snapshot.body.generated_at + timedelta(seconds=1)}
    )
    return ResearchSnapshot(
        schema_version=1,
        body=body,
        body_sha256=hashlib.sha256(canonical_bytes(body.model_dump(mode="json"))).hexdigest(),
    )
