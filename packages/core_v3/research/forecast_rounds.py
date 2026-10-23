"""预测轮次以真实 attempt 父链区分恢复与修订，业务缓存不决定模型副作用。"""

from datetime import datetime
from typing import Literal, cast

from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.input_models import ForecastInputs, digest
from packages.core_v3.horizons import Horizon, parse_horizon
from packages.core_v3.research.evidence_sources import canonical
from packages.core_v3.research.model_turn_store import lineage
from packages.core_v3.research.prepared import utc_datetime
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.state_machine import JsonValue, ResearchStage, ResearchState

_CURRENT = ("forecast", "forecast_views", "forecast_round")
_UPSTREAM = ("prepared", "evidence", "base_rate_inputs")


def invalid(reason: str) -> CoreError:
    return CoreError(
        ErrorCode.STAGE_TRANSITION_INVALID, "预测轮次与实际研究归属不一致。", reason=reason
    )


class ForecastRound(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    schema_version: Literal[1] = 1
    run_id: str
    symbol: str
    horizon: Horizon = "4h"
    as_of: datetime
    stage: Literal["forecast"] = "forecast"
    attempt_id: str
    upstream_sha256: dict[str, str]
    input_sha256: str | None = None

    @field_validator("schema_version", mode="before")
    @classmethod
    def integer_version(cls, value: object) -> object:
        if type(value) is not int or value != 1:
            raise ValueError("预测轮次版本必须为整数 1。")
        return value

    @field_validator("as_of")
    @classmethod
    def utc_time(cls, value: datetime) -> datetime:
        return utc_datetime(value)


def upstream(context: StageContext) -> dict[str, str]:
    return {key: digest(context.run.checkpoint.get(key)) for key in _UPSTREAM}


def _start(context: StageContext) -> ForecastRound:
    checkpoint = context.run.checkpoint
    history = checkpoint.get("forecast_history", [])
    if not isinstance(history, list):
        raise invalid("forecast_history_invalid")
    archived: dict[str, JsonValue] = {key: checkpoint[key] for key in _CURRENT if key in checkpoint}
    current = ForecastRound(
        run_id=context.run.run_id,
        symbol=context.run.symbol,
        horizon=parse_horizon(context.run.horizon),
        as_of=context.run.as_of,
        attempt_id=context.attempt_id,
        upstream_sha256=upstream(context),
    )
    context.save_checkpoint(
        {
            **{key: value for key, value in checkpoint.items() if key not in _CURRENT},
            "forecast_history": [*history, archived] if archived else list(history),
            "forecast_round": cast(dict[str, JsonValue], current.model_dump(mode="json")),
        }
    )
    return current


def enter_round(context: StageContext) -> ForecastRound:
    run = context.run
    owner = context.get_attempt(context.attempt_id)
    if (
        run.state is not ResearchState.RUNNING
        or run.stage is not ResearchStage.FORECAST
        or owner.status != "executing"
    ):
        raise invalid("forecast_stage_or_attempt_invalid")
    if "forecast_round" not in run.checkpoint:
        return _start(context)
    try:
        old = ForecastRound.model_validate_json(canonical(run.checkpoint["forecast_round"]))
    except (ValidationError, ValueError, TypeError) as error:
        raise invalid("forecast_round_invalid") from error
    if (old.run_id, old.symbol, old.horizon, old.as_of) != (
        run.run_id,
        run.symbol,
        run.horizon,
        run.as_of,
    ):
        raise invalid("forecast_round_identity_mismatch")
    ancestors = lineage(context, context.attempt_id)
    if old.attempt_id not in ancestors:
        if context.get_attempt(old.attempt_id).status != "completed":
            raise invalid("forecast_round_owner_outside_lineage")
        return _start(context)
    if old.upstream_sha256 != upstream(context):
        raise invalid("forecast_round_upstream_changed")
    if "forecast" in run.checkpoint:
        context.save_checkpoint(
            {key: value for key, value in run.checkpoint.items() if key != "forecast"}
        )
    return old


def bind_inputs(context: StageContext, current: ForecastRound, inputs: ForecastInputs) -> None:
    actual = digest(inputs.input_manifest)
    if current.input_sha256 not in (None, actual):
        raise invalid("forecast_round_input_manifest_changed")
    if current.input_sha256 is None:
        saved = current.model_copy(update={"input_sha256": actual})
        context.save_checkpoint(
            {
                **context.run.checkpoint,
                "forecast_round": cast(dict[str, JsonValue], saved.model_dump(mode="json")),
            }
        )
