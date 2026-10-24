"""录制取消与评估器本身的取消不能混同。"""

import asyncio
from pathlib import Path

import pytest

from packages.core_v3.evaluation.replay_models import ExchangePin, NativePrompt, NativeRecording
from packages.core_v3.evaluation.replay_native import replay_native
from packages.core_v3.evaluation.replay_store import file_ref
from packages.core_v3.research.cassette_storage import CassetteStore
from packages.core_v3.research.dsh_outcomes import RecordingDshSession
from packages.core_v3.research.dsh_session import PromptIntent


class CancelledManager:
    async def complete(self, intent: PromptIntent, *, send: bool, timeout: float = 900):
        raise asyncio.CancelledError


async def cancelled_recording(root: Path) -> NativeRecording:
    store = CassetteStore(root / "recordings.db", root / "originals")
    intent = PromptIntent("synthetic-session", "synthetic-request", "synthetic prompt", "stream")
    recorder = RecordingDshSession(CancelledManager(), store, "operation")
    with pytest.raises(asyncio.CancelledError):
        await recorder.complete(intent, send=True)
    original = next((root / "originals").glob("*.json"))
    return NativeRecording(
        adapter="native",
        database=file_ref(root, root / "recordings.db"),
        directory="originals",
        cassette_id="operation",
        exchanges=(
            ExchangePin(
                sequence=0,
                original=file_ref(root, original),
                request=store.load("operation:dsh-outcomes", 0).request,
            ),
        ),
        prompts=(
            NativePrompt(
                session_id=intent.session_id,
                request_id=intent.request_id,
                text=intent.text,
                stream_id=intent.stream_id,
                send=True,
            ),
        ),
    )


async def test_recorded_cancel_is_reproduced_without_running_a_model(tmp_path: Path) -> None:
    spec = await cancelled_recording(tmp_path)
    result = await replay_native(tmp_path, spec)
    assert (
        result.kind == "cancelled" and result.namespace == "native_cancel" and result.consumed == 1
    )


async def test_evaluator_cancel_is_propagated_instead_of_becoming_a_match(tmp_path: Path) -> None:
    spec = await cancelled_recording(tmp_path)

    async def cancelled_evaluator():
        task = asyncio.current_task()
        assert task is not None
        task.cancel()
        return await replay_native(tmp_path, spec)

    with pytest.raises(asyncio.CancelledError):
        await asyncio.create_task(cancelled_evaluator())
