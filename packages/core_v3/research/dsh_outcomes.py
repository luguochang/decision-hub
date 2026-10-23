"""录制会话级语义结果，使截止超时和外部取消可立即离线复现。"""

import asyncio
import base64
import binascii
import json
from dataclasses import asdict
from typing import Literal, Protocol, Self

from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research.cassette_storage import (
    CassetteStore,
    RequestData,
    ResponseData,
    mismatch,
)
from packages.core_v3.research.dsh_events import (
    PROVIDER_CREDENTIAL_ERRORS,
    DshTurnResult,
    EventJournal,
    integer,
    invalid,
)
from packages.core_v3.research.dsh_recording import SAFE_REASONS
from packages.core_v3.research.dsh_session import PromptIntent


class DshCompleter(Protocol):
    async def complete(
        self, intent: PromptIntent, *, send: bool, timeout: float = 900
    ) -> DshTurnResult: ...


class SessionOutcome(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    kind: Literal["success", "error", "cancelled"]
    result: DshTurnResult | None = None
    error_code: ErrorCode | None = None
    reason: str | None = None
    provider_error_code: str | None = None

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.reason is not None and self.reason not in SAFE_REASONS:
            raise ValueError("录制原因必须属于固定安全白名单。")
        if self.provider_error_code is not None and (
            self.kind != "error" or self.provider_error_code not in PROVIDER_CREDENTIAL_ERRORS
        ):
            raise ValueError("上游错误只保留已定义的安全凭据错误码。")
        if self.kind == "success":
            valid = self.result is not None and self.error_code is None and self.reason is None
        elif self.kind == "error":
            valid = self.result is None and self.error_code is not None
        else:
            valid = self.result is None and self.error_code is None and self.reason is None
        if not valid:
            raise ValueError("会话结果分支与内容不一致。")
        return self


def outcome_request(intent: PromptIntent, send: bool) -> RequestData:
    # 截止时长是在线执行设置；回放复现既有结果而不再等待原时长。
    body = json.dumps({"intent": asdict(intent), "send": send}, sort_keys=True, ensure_ascii=False)
    return RequestData(
        method="DSH_SESSION",
        url="dsh://logical/session-outcome",
        headers=(),
        body_b64=base64.b64encode(body.encode("utf-8")).decode("ascii"),
    )


def validate_turn(intent: PromptIntent, result: DshTurnResult, *, send: bool) -> None:
    if result.session_id != intent.session_id or result.request_id != intent.request_id:
        raise invalid("outcome_identity_mismatch")
    integer(result.baseline, minimum=-1)
    for value in (result.turn, result.user_seq, result.assistant_seq, result.end_seq):
        integer(value)
    if result.baseline < intent.baseline or (not send and result.baseline != intent.baseline):
        raise invalid("outcome_baseline_regressed")
    journal = EventJournal()
    journal.add([{"type": "event", "event": event} for event in result.events])
    verified = journal.completed(intent.session_id, intent.request_id, result.baseline)
    if verified is None:
        raise invalid("outcome_completion_unproven")
    try:
        expected = json.dumps(asdict(verified), sort_keys=True, ensure_ascii=False, allow_nan=False)
        actual = json.dumps(asdict(result), sort_keys=True, ensure_ascii=False, allow_nan=False)
    except (ValueError, TypeError):
        raise invalid("outcome_invalid_json") from None
    if actual != expected:
        raise invalid("outcome_proof_mismatch")


class RecordingDshSession:
    def __init__(self, manager: DshCompleter, store: CassetteStore, cassette_id: str) -> None:
        self.manager = manager
        self.store = store
        self.channel = f"{cassette_id}:dsh-outcomes"

    def _append(self, request: RequestData, outcome: SessionOutcome) -> None:
        self.store.append(
            self.channel,
            request,
            response=ResponseData(
                status=200,
                headers=(),
                body_b64=base64.b64encode(outcome.model_dump_json().encode("utf-8")).decode(
                    "ascii"
                ),
            ),
        )

    async def complete(
        self, intent: PromptIntent, *, send: bool, timeout: float = 900
    ) -> DshTurnResult:
        request = outcome_request(intent, send)
        try:
            result = await self.manager.complete(intent, send=send, timeout=timeout)
            validate_turn(intent, result, send=send)
        except asyncio.CancelledError:
            self._append(request, SessionOutcome(kind="cancelled"))
            raise
        except CoreError as error:
            reason = error.context.get("reason")
            provider_code = error.context.get("provider_error_code")
            self._append(
                request,
                SessionOutcome(
                    kind="error",
                    error_code=error.code,
                    reason=reason if isinstance(reason, str) and reason in SAFE_REASONS else None,
                    provider_error_code=(
                        provider_code
                        if isinstance(provider_code, str)
                        and provider_code in PROVIDER_CREDENTIAL_ERRORS
                        else None
                    ),
                ),
            )
            raise
        self._append(request, SessionOutcome(kind="success", result=result))
        return result


class ReplayDshSession:
    """只依赖原件；校验严格输入，失败结果消耗一条，不连接实际会话。"""

    def __init__(self, store: CassetteStore, cassette_id: str) -> None:
        self.store = store
        self.channel = f"{cassette_id}:dsh-outcomes"
        self.sequence = 0

    async def complete(
        self, intent: PromptIntent, *, send: bool, timeout: float = 900
    ) -> DshTurnResult:
        exchange = self.store.load(self.channel, self.sequence)
        if (
            exchange.request.fingerprint() != outcome_request(intent, send).fingerprint()
            or exchange.response is None
            or exchange.response.status != 200
            or exchange.error is not None
        ):
            raise mismatch(self.channel, self.sequence)
        try:
            raw = base64.b64decode(exchange.response.body_b64, validate=True)
            outcome = SessionOutcome.model_validate_json(raw)
            if outcome.result is not None:
                validate_turn(intent, outcome.result, send=send)
        except (ValidationError, ValueError, binascii.Error, CoreError):
            raise mismatch(self.channel, self.sequence) from None
        self.sequence += 1
        if outcome.kind == "cancelled":
            raise asyncio.CancelledError
        if outcome.error_code is not None:
            context = {} if outcome.reason is None else {"reason": outcome.reason}
            if outcome.provider_error_code is not None:
                context["provider_error_code"] = outcome.provider_error_code
            raise CoreError(outcome.error_code, "录制中的 DSH 会话未完成。", **context)
        if outcome.result is None:
            raise mismatch(self.channel, self.sequence - 1)
        return outcome.result
