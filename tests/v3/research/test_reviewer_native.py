"""真实临时原生录制/重开纯回放；无 HTTP、模型或外部服务。"""

from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.base_rate_models import canonical_bytes
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.model_turn import ModelTurnExecutor
from packages.core_v3.research.review_inputs import VerifiedReviewInputs
from packages.core_v3.research.reviewer import IndependentReviewer
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.session_log import SessionLogStore
from packages.core_v3.research.state_machine import JsonValue, ResearchStore

from .test_model_turn_support import Backend, SimulatedCrash
from .test_review_models import response
from .test_reviewer_support import review_case


class ReviewBackend(Backend):
    def __init__(self, output: dict[str, JsonValue]) -> None:
        super().__init__()
        self.output = output

    async def rpc(
        self, method: str, request: dict[str, JsonValue], rpc_id: str
    ) -> dict[str, JsonValue]:
        try:
            return await super().rpc(method, request, rpc_id)
        finally:
            if method == "session/prompt":
                frames = [frame for history in self.history.values() for frame in history]
                frames.extend(getattr(self, "pending", []))
                for frame in frames:
                    event = cast(dict[str, JsonValue], frame["event"])
                    if event["type"] == "assistant/message":
                        data = cast(dict[str, JsonValue], event["data"])
                        data["message"] = {
                            "content": [
                                {"type": "text", "text": canonical_bytes(self.output).decode()}
                            ]
                        }


@dataclass
class ReviewEnvironment:
    context: StageContext
    inputs: VerifiedReviewInputs
    executions: ExecutionStore
    cassettes: CassetteStore
    logs: SessionLogStore
    backend: ReviewBackend
    workspace: Path

    def reviewer(self, *, live: bool) -> IndependentReviewer:
        reopened = CassetteStore(self.cassettes.db_path, self.cassettes.directory)
        return IndependentReviewer(
            ModelTurnExecutor(
                reopened,
                self.logs,
                self.workspace,
                manager_factory=self.backend.factory if live else None,
            )
        )

    def resume(self) -> StageContext:
        run = self.executions.store.get_run(self.context.run.run_id)
        assert run is not None
        attempt = self.executions.begin(run)
        self.context = StageContext(self.executions, run, attempt.attempt_id)
        return self.context


async def environment(
    db_path: Path, tmp_path: Path, output: dict[str, JsonValue] | None = None
) -> ReviewEnvironment:
    context, inputs = await review_case(db_path)
    return ReviewEnvironment(
        context,
        inputs,
        ExecutionStore(ResearchStore(db_path)),
        CassetteStore(db_path, tmp_path / "review-cassettes"),
        SessionLogStore(db_path),
        ReviewBackend(response() if output is None else output),
        tmp_path,
    )


async def test_record_then_reopen_without_factory_reparses_original_not_cached_approval(
    db_path: Path,
    tmp_path: Path,
) -> None:
    value = await environment(db_path, tmp_path)
    first = await value.reviewer(live=True).review(value.context, value.inputs)
    assert value.logs.read(first.session_id)
    assert first.session_id not in {
        value.inputs.parents.inputs.evidence.session_id,
        *(view.session_id for view in value.inputs.parents.forecast.views),
    }
    value.context.save_checkpoint(
        {**value.context.run.checkpoint, "review": {"summary": "伪造缓存批准"}}
    )
    second = await value.reviewer(live=False).review(value.resume(), value.inputs)
    assert second.summary == first.summary and second.original_response == first.original_response
    assert second.session_id == first.session_id and second.request_id == first.request_id
    assert second.attempt_id != first.attempt_id and second.cassette_id != first.cassette_id
    assert (
        value.backend.calls.count("session/prompt")
        == value.backend.calls.count("session/create")
        == 1
    )


async def test_bad_business_resume_is_pure_replay_with_same_review_rejected(
    db_path: Path,
    tmp_path: Path,
) -> None:
    raw: dict[str, JsonValue] = {
        **response(),
        "findings": [
            {"severity": "minor", "message": "合成伪来源。", "evidence_source_ids": ["unknown"]},
        ],
    }
    value = await environment(db_path, tmp_path, raw)
    for live in (True, False):
        context = value.context if live else value.resume()
        with pytest.raises(CoreError) as caught:
            await value.reviewer(live=live).review(context, value.inputs)
        assert caught.value.code is ErrorCode.REVIEW_REJECTED
        assert "review" not in context.run.checkpoint
    assert value.backend.calls.count("session/prompt") == 1
    assert len(value.backend.history) == 1
    assert value.logs.read(next(iter(value.backend.history)))


async def test_prompt_ack_unknown_resumes_observation_without_new_session_or_post(
    db_path: Path,
    tmp_path: Path,
) -> None:
    value = await environment(db_path, tmp_path)
    value.backend.crash_after_user = True
    with pytest.raises(SimulatedCrash):
        await value.reviewer(live=True).review(value.context, value.inputs)
    session = next(iter(value.backend.history))
    value.backend.history[session].extend(value.backend.pending)
    decision = await value.reviewer(live=True).review(value.resume(), value.inputs)
    assert decision.verdict == "approve" and decision.session_id == session
    assert (
        value.backend.calls.count("session/prompt")
        == value.backend.calls.count("session/create")
        == 1
    )
    slots = cast(dict[str, JsonValue], value.context.run.checkpoint["model_turns"])
    assert cast(dict[str, JsonValue], slots["review:independent"])["mode"] == "observe"


async def test_crash_after_raw_success_before_business_checkpoint_resumes_offline(
    db_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    value = await environment(db_path, tmp_path)
    save = value.context.save_checkpoint

    def crash(checkpoint: dict[str, JsonValue]) -> object:
        if "review" in checkpoint:
            raise SimulatedCrash
        return save(checkpoint)

    monkeypatch.setattr(value.context, "save_checkpoint", crash)
    with pytest.raises(SimulatedCrash):
        await value.reviewer(live=True).review(value.context, value.inputs)
    slots = cast(dict[str, JsonValue], value.context.run.checkpoint["model_turns"])
    assert cast(dict[str, JsonValue], slots["review:independent"])["turn_recorded"] is True
    decision = await value.reviewer(live=False).review(value.resume(), value.inputs)
    assert decision.verdict == "approve" and value.backend.calls.count("session/prompt") == 1
