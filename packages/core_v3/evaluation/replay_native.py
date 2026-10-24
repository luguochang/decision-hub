"""固定原生语义回放，保留真实日志验证及取消的所有权。"""

import asyncio
from pathlib import Path

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.evaluation.replay_http import checked_store
from packages.core_v3.evaluation.replay_models import NativeRecording, Outcome
from packages.core_v3.evaluation.replay_store import problem
from packages.core_v3.research.dsh_outcomes import ReplayDshSession, outcome_request
from packages.core_v3.research.dsh_session import PromptIntent


def _check_cancel() -> None:
    task = asyncio.current_task()
    if task is not None and task.cancelling():
        raise asyncio.CancelledError


async def replay_native(root: Path, spec: NativeRecording) -> Outcome:
    _check_cancel()
    replay = ReplayDshSession(checked_store(root, spec), spec.cassette_id)
    if len(spec.prompts) != len(spec.exchanges):
        problem("native_prompt_coverage_mismatch")
    for prompt, pin in zip(spec.prompts, spec.exchanges, strict=True):
        intent = PromptIntent(
            prompt.session_id, prompt.request_id, prompt.text, prompt.stream_id, prompt.baseline
        )
        if outcome_request(intent, prompt.send) != pin.request:
            problem("native_registered_prompt_mismatch")
        _check_cancel()
        try:
            await replay.complete(intent, send=prompt.send)
        except asyncio.CancelledError:
            _check_cancel()
            if replay.sequence != len(spec.exchanges):
                problem("cancel_before_registered_end")
            return Outcome(
                kind="cancelled",
                namespace="native_cancel",
                code="cancelled",
                consumed=replay.sequence,
            )
        except CoreError as error:
            if error.code in {ErrorCode.REPLAY_MISMATCH, ErrorCode.CASSETTE_NOT_FOUND}:
                raise
            if replay.sequence != len(spec.exchanges):
                problem("native_failure_before_registered_end")
            return Outcome(
                kind="error", namespace="core", code=error.code.value, consumed=replay.sequence
            )
    return Outcome(kind="success", namespace="none", code="success", consumed=replay.sequence)
