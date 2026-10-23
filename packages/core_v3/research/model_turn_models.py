"""模型轮次身份与业务无关；完整意图和冻结输入随原件保存。"""

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research.dsh_events import DshTurnResult
from packages.core_v3.research.dsh_session import PromptIntent
from packages.core_v3.research.dsh_wire import json_object
from packages.core_v3.research.state_machine import JsonValue, ResearchStage


def canonical(value: object) -> str:
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )


def input_hash(value: dict[str, JsonValue]) -> str:
    return hashlib.sha256(canonical(json_object(value)).encode("utf-8")).hexdigest()


def invalid(reason: str) -> CoreError:
    return CoreError(ErrorCode.REPLAY_MISMATCH, "模型轮次身份或原件不一致。", reason=reason)


@dataclass(frozen=True)
class RecordedModelTurn:
    result: DshTurnResult
    cassette_id: str
    input_sha256: str


class ModelTurnExecution(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid", allow_inf_nan=False)
    run_id: str
    symbol: str
    horizon: str
    as_of: datetime
    stage: ResearchStage
    slot: str
    input_manifest: dict[str, JsonValue]
    input_sha256: str
    workspace_path: str
    preset: str
    requested_session_id: str | None
    attempt_id: str
    cassette_id: str
    parent_cassette_id: str | None
    mode: Literal["send", "observe", "replay"]
    send: bool
    intent: PromptIntent
    observed_baseline: int | None = None
    turn_recorded: bool = False

    @field_validator("observed_baseline", mode="before")
    @classmethod
    def exact_baseline(cls, value: object) -> object:
        if value is not None and (type(value) is not int or value < -1):
            raise ValueError("实际基线必须是大于等于 -1 的整数。")
        return value
