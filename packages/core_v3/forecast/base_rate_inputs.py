"""把历史训练小时清单单独归档，恢复和 FORECAST 只读取冻结原件。"""

from datetime import datetime, timedelta
from decimal import DecimalException
from typing import cast
from urllib.parse import quote

from pydantic import ValidationError

from packages.core_v3.feature_store.storage import Feature, FeatureStore
from packages.core_v3.forecast.base_rate import insufficient
from packages.core_v3.forecast.base_rate_models import (
    BaseRateConfig,
    BaseRateInputs,
    BaseRateModel,
    HourlyCandle,
    canonical_bytes,
    utc,
)
from packages.core_v3.horizons import horizon_hours, parse_horizon
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.state_machine import JsonValue, ResearchRun


class BaseRateReference(BaseRateModel):
    run_id: str
    symbol: str
    horizon: str
    as_of: datetime
    config_sha256: str
    manifest_sha256: str
    artifact_observation_id: str
    latest_known_at: datetime
    candle_count: int


def _source_uri(run_id: str) -> str:
    return "feature-store://base-rate-inputs/" + quote(run_id, safe="")


def _candle(feature: Feature, opened: datetime) -> HourlyCandle:
    raw = feature.data.get("raw")
    if not isinstance(raw, list):
        raise insufficient("hourly_original_missing")
    return HourlyCandle.model_validate(
        {
            "open_at": opened,
            "known_at": feature.known_at,
            "source_id": feature.source_id,
            "raw": tuple(cast(list[object], raw)),
            **{
                key: feature.data.get(key)
                for key in ("open", "high", "low", "close", "volume", "volume_ccy", "volume_quote")
            },
        }
    )


def _validate_binding(
    run: ResearchRun, frozen: BaseRateInputs, reference: BaseRateReference
) -> None:
    expected = (run.run_id, run.symbol, run.horizon, run.as_of)
    if (
        (frozen.run_id, frozen.symbol, frozen.horizon, frozen.as_of) != expected
        or (reference.run_id, reference.symbol, reference.horizon, reference.as_of) != expected
        or reference.config_sha256 != frozen.config.sha256
        or reference.manifest_sha256 != frozen.manifest_sha256
        or reference.candle_count != len(frozen.candles)
        or not frozen.candles
        or reference.latest_known_at != max(item.known_at for item in frozen.candles)
    ):
        raise insufficient("frozen_training_identity_mismatch")


def load_base_rate_inputs(run: ResearchRun, artifacts: ArtifactStore) -> BaseRateInputs:
    try:
        reference = BaseRateReference.model_validate_json(
            canonical_bytes(run.checkpoint.get("base_rate_inputs"))
        )
        observation = artifacts.get_observation(reference.artifact_observation_id)
        if observation is None or (
            observation.content_sha256 != reference.manifest_sha256
            or observation.source_id != "base_rate_inputs:" + reference.manifest_sha256
            or observation.source_uri != _source_uri(run.run_id)
            or observation.media_type != "application/json"
            or observation.known_at != reference.latest_known_at
            or observation.known_at >= run.as_of
        ):
            raise insufficient("frozen_training_original_mismatch")
        frozen = BaseRateInputs.model_validate_json(artifacts.read(observation.content_sha256))
        _validate_binding(run, frozen, reference)
        return frozen
    except (ValidationError, ValueError, TypeError, DecimalException) as error:
        raise insufficient("frozen_training_input_invalid") from error


class BaseRateFreezer:
    def __init__(
        self,
        feature_store: FeatureStore,
        artifacts: ArtifactStore,
        config: BaseRateConfig | None = None,
    ) -> None:
        self.feature_store, self.artifacts = feature_store, artifacts
        self.config = BaseRateConfig() if config is None else config

    def __call__(self, context: StageContext) -> None:
        if "base_rate_inputs" in context.run.checkpoint:
            frozen = load_base_rate_inputs(context.run, self.artifacts)
            if frozen.config != self.config:
                raise insufficient("frozen_training_config_mismatch")
            return
        frozen = self._collect(context.run)
        content = canonical_bytes(frozen.model_dump(mode="json"))
        latest = max(item.known_at for item in frozen.candles)
        observation = self.artifacts.put(
            content,
            source_id="base_rate_inputs:" + frozen.manifest_sha256,
            source_uri=_source_uri(context.run.run_id),
            known_at=latest,
            media_type="application/json",
        )
        reference = BaseRateReference(
            run_id=frozen.run_id,
            symbol=frozen.symbol,
            horizon=frozen.horizon,
            as_of=frozen.as_of,
            config_sha256=self.config.sha256,
            manifest_sha256=frozen.manifest_sha256,
            artifact_observation_id=observation.observation_id,
            latest_known_at=latest,
            candle_count=len(frozen.candles),
        )
        context.save_checkpoint(
            {
                **context.run.checkpoint,
                "base_rate_inputs": cast(dict[str, JsonValue], reference.model_dump(mode="json")),
            }
        )

    def _collect(self, run: ResearchRun) -> BaseRateInputs:
        try:
            if horizon_hours(parse_horizon(run.horizon)) != self.config.horizon_hours:
                raise insufficient("unsupported_horizon")
            candles: list[HourlyCandle] = []
            start = run.as_of - timedelta(
                days=self.config.window_days, hours=self.config.warmup_hours
            )
            for row in self.feature_store.get_features_as_of(run.symbol, run.as_of, ["kline_1h"]):
                if row.known_at >= run.as_of:
                    continue
                if row.symbol != run.symbol or row.feature_type != "kline_1h":
                    raise insufficient("hourly_source_identity_mismatch")
                event_time = row.data.get("event_time")
                if not isinstance(event_time, str):
                    raise insufficient("hourly_original_missing")
                opened = utc(datetime.fromisoformat(event_time))
                if opened >= start:
                    candles.append(_candle(row, opened))
            if not candles:
                raise insufficient("no_hourly_candles")
            return BaseRateInputs.model_validate(
                {
                    "schema_version": self.config.version,
                    "run_id": run.run_id,
                    "symbol": run.symbol,
                    "horizon": run.horizon,
                    "as_of": run.as_of,
                    "config": self.config,
                    "candles": tuple(candles),
                }
            )
        except (ValidationError, ValueError, TypeError, DecimalException, OverflowError) as error:
            raise insufficient("invalid_hourly_original") from error
