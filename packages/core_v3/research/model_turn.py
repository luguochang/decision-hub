"""可恢复模型轮次执行壳；领域解析在原始结果与日志持久化之后。"""

import base64
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from pydantic import ValidationError

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.dsh_events import DshTurnResult
from packages.core_v3.research.dsh_outcomes import (
    RecordingDshSession,
    ReplayDshSession,
    SessionOutcome,
    outcome_request,
)
from packages.core_v3.research.dsh_recording import RecordingDshConnection
from packages.core_v3.research.dsh_session import DshSessionManager, PromptIntent
from packages.core_v3.research.model_turn_models import (
    ModelTurnExecution,
    RecordedModelTurn,
    input_hash,
    invalid,
)
from packages.core_v3.research.model_turn_observer import SnapshotConnection
from packages.core_v3.research.model_turn_store import (
    TurnStore,
    mapping,
    namespace,
    parse,
    same_round,
)
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.session_log import SessionLogStore
from packages.core_v3.research.state_machine import JsonValue


class ModelTurnExecutor:
    def __init__(
        self,
        cassettes: CassetteStore,
        session_logs: SessionLogStore,
        workspace_path: Path,
        *,
        manager_factory: Callable[[], Awaitable[DshSessionManager]] | None = None,
        preset: str = "decision-hub-v3",
    ) -> None:
        self.cassettes, self.logs = cassettes, session_logs
        self.workspace_path, self.preset = workspace_path.resolve(), preset
        self.manager_factory = manager_factory
        self.store = TurnStore(cassettes, str(self.workspace_path), preset)

    async def complete(
        self,
        context: StageContext,
        *,
        slot: str,
        input_manifest: dict[str, JsonValue],
        prompt: str,
        session_id: str | None = None,
    ) -> RecordedModelTurn:
        if not slot.strip() or not prompt.strip() or not self.preset.strip():
            raise invalid("model_turn_empty_input")
        digest = input_hash(input_manifest)
        old = self._previous(context, slot, digest, prompt, session_id)
        if old is not None:
            self._validate_call(old, digest, prompt, session_id)
            source = self._success_source(context, old)
            if old.attempt_id == context.attempt_id:
                if source is None:
                    raise invalid("model_turn_attempt_reused")
                result = await ReplayDshSession(self.cassettes, source.cassette_id).complete(
                    source.intent, send=source.send
                )
                return self._finish(context, old, result)
            execution = self._continue(context, old, source)
        else:
            execution, source = (
                self._fresh(context, slot, input_manifest, digest, prompt, session_id),
                None,
            )
        if source is None and self.manager_factory is None:
            raise self._unavailable()
        self.store.start(context, execution)
        if source is not None:
            completer = ReplayDshSession(self.cassettes, source.cassette_id)
            self.store.arm(execution)
            result = await RecordingDshSession(
                completer, self.cassettes, execution.cassette_id
            ).complete(execution.intent, send=execution.send)
        else:
            result = await self._live(context, execution)
        return self._finish(context, execution, result)

    def _previous(
        self, context: StageContext, slot: str, digest: str, prompt: str, session_id: str | None
    ) -> ModelTurnExecution | None:
        old = self.store.current(context, slot)
        if old is not None and not self.store.is_armed(old):
            self._validate_call(old, digest, prompt, session_id)
            if old.attempt_id == context.attempt_id:
                raise invalid("model_turn_attempt_reused")
            self.store.retire_unarmed(context, old)
            old = self.store.current(context, slot)
        if old is not None and not same_round(context, old):
            self.store.archive(context, old)
            return None
        return old

    def _unavailable(self) -> CoreError:
        return CoreError(
            ErrorCode.STAGE_TRANSITION_INVALID,
            "实际模型连接尚未配置。",
            reason="model_manager_unavailable",
        )

    def _validate_call(
        self, old: ModelTurnExecution, digest: str, prompt: str, session_id: str | None
    ) -> None:
        if (old.input_sha256, old.intent.text, old.requested_session_id) != (
            digest,
            prompt,
            session_id,
        ):
            raise invalid("model_turn_saved_input_mismatch")

    def _fresh(
        self,
        context: StageContext,
        slot: str,
        manifest: dict[str, JsonValue],
        digest: str,
        prompt: str,
        session_id: str | None,
    ) -> ModelTurnExecution:
        stage = context.run.stage
        if stage is None:
            raise invalid("model_turn_stage_missing")
        selected = "session-" + str(uuid4()) if session_id is None else session_id
        records = self.logs.read(selected)
        intent = PromptIntent(
            selected, str(uuid4()), prompt, str(uuid4()), records[-1].event_seq if records else -1
        )
        return ModelTurnExecution(
            run_id=context.run.run_id,
            symbol=context.run.symbol,
            horizon=context.run.horizon,
            as_of=context.run.as_of,
            stage=stage,
            slot=slot,
            input_manifest=manifest,
            input_sha256=digest,
            workspace_path=str(self.workspace_path),
            preset=self.preset,
            requested_session_id=session_id,
            attempt_id=context.attempt_id,
            cassette_id=namespace(context, slot, context.attempt_id),
            parent_cassette_id=None,
            mode="send",
            send=True,
            intent=intent,
        )

    def _continue(
        self, context: StageContext, old: ModelTurnExecution, source: ModelTurnExecution | None
    ) -> ModelTurnExecution:
        intent = (
            old.intent
            if source is not None
            else replace(old.intent, baseline=self.store.baseline(old))
        )
        return old.model_copy(
            update={
                "attempt_id": context.attempt_id,
                "cassette_id": namespace(context, old.slot, context.attempt_id),
                "parent_cassette_id": old.cassette_id,
                "mode": "replay" if source is not None else "observe",
                "intent": intent,
                "send": old.send if source is not None else False,
                "observed_baseline": None,
                "turn_recorded": False,
            }
        )

    def _has_success(self, execution: ModelTurnExecution) -> bool:
        try:
            exchange = self.cassettes.load(f"{execution.cassette_id}:dsh-outcomes", 0)
        except CoreError as error:
            if error.code is ErrorCode.CASSETTE_NOT_FOUND and not execution.turn_recorded:
                return False
            raise
        if (
            exchange.request != outcome_request(execution.intent, execution.send)
            or exchange.response is None
            or exchange.response.status != 200
            or exchange.error is not None
        ):
            raise invalid("model_turn_outcome_mismatch")
        try:
            outcome = SessionOutcome.model_validate_json(
                base64.b64decode(exchange.response.body_b64, validate=True)
            )
        except (ValidationError, ValueError) as error:
            raise invalid("model_turn_outcome_invalid") from error
        if execution.turn_recorded and outcome.kind != "success":
            raise invalid("model_turn_success_original_missing")
        return outcome.kind == "success"

    def _success_source(
        self, context: StageContext, old: ModelTurnExecution
    ) -> ModelTurnExecution | None:
        if self._has_success(old):
            return old
        if old.mode == "replay":
            groups = mapping(context.run.checkpoint.get("model_turn_segments", {}))
            values = groups.get(old.slot)
            if not isinstance(values, list):
                raise invalid("invalid_model_turn_segments")
            for value in reversed(values[:-1]):
                candidate = parse(value)
                if candidate.intent != old.intent or candidate.send != old.send:
                    raise invalid("model_turn_replay_source_mismatch")
                if self._has_success(candidate):
                    return candidate
            raise invalid("model_turn_replay_source_missing")
        return None

    async def _live(self, context: StageContext, execution: ModelTurnExecution) -> DshTurnResult:
        if self.manager_factory is None:
            raise self._unavailable()
        raw = await self.manager_factory()
        connection = RecordingDshConnection(self.cassettes, execution.cassette_id, raw.connection)

        def save(baseline: int) -> None:
            if baseline < execution.intent.baseline:
                raise invalid("model_turn_snapshot_regressed")
            self.store.save_baseline(context, execution, baseline)

        manager = DshSessionManager(
            SnapshotConnection(connection, save) if execution.mode == "send" else connection
        )
        self.store.arm(execution)
        if execution.mode == "send" and execution.requested_session_id is None:
            workspace = await manager.create_workspace(str(self.workspace_path))
            await manager.create_session(
                workspace, self.preset, session_id=execution.intent.session_id
            )
        return await RecordingDshSession(manager, self.cassettes, execution.cassette_id).complete(
            execution.intent, send=execution.send
        )

    def _finish(
        self, context: StageContext, execution: ModelTurnExecution, result: DshTurnResult
    ) -> RecordedModelTurn:
        self.logs.append(result.session_id, result.events)
        current = self.store.current(context, execution.slot)
        if current is None or current.cassette_id != execution.cassette_id:
            raise invalid("model_turn_current_changed")
        self.store.update(context, current.model_copy(update={"turn_recorded": True}))
        return RecordedModelTurn(result, execution.cassette_id, execution.input_sha256)
