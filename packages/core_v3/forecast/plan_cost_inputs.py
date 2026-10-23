"""费用政策、预估资金费原件和研究清单独立冻结，恢复仅核原件。"""

import hashlib
from datetime import datetime, timedelta
from decimal import DecimalException
from typing import cast
from urllib.parse import quote

from pydantic import ValidationError

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.funding_adapter import (
    FUNDING_QUOTE_URL,
    funding_data,
)
from packages.core_v3.feature_store.storage import Feature, FeatureStore
from packages.core_v3.forecast.base_rate_models import BaseRateModel, canonical_bytes
from packages.core_v3.forecast.plan_cost_models import FundingQuote, PaperCostPolicy, PlanCostInputs
from packages.core_v3.horizons import horizon_hours, parse_horizon
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.state_machine import (
    JsonValue,
    ResearchRun,
    ResearchStage,
    ResearchState,
)
from packages.core_v3.symbols import to_okx_inst_id


def _missing(reason: str) -> CoreError:
    return CoreError(ErrorCode.FEATURE_NOT_FOUND, "成本输入缺失或冻结原件不一致。", reason=reason)


class PlanCostReference(BaseRateModel):
    run_id: str
    symbol: str
    horizon: str
    as_of: datetime
    target_end: datetime
    manifest_sha256: str
    artifact_observation_id: str
    policy_observation_id: str
    quote_observation_id: str


def _manifest_uri(run_id: str) -> str:
    return "feature-store://plan-cost-inputs/" + quote(run_id, safe="")


def _quote_uri(symbol: str) -> str:
    return FUNDING_QUOTE_URL + "?instId=" + to_okx_inst_id(symbol)


def _policy_source(policy: PaperCostPolicy, content: bytes) -> str:
    digest = hashlib.sha256(content).hexdigest()
    return f"paper_cost_policy:{policy.policy_id}:{policy.version}:{digest}"


def _check_original(
    artifacts: ArtifactStore,
    identity: str,
    *,
    content: bytes,
    source_id: str,
    source_uri: str,
    known_at: datetime,
) -> None:
    observation = artifacts.get_observation(identity)
    digest = hashlib.sha256(content).hexdigest()
    if observation is None or (
        observation.content_sha256 != digest
        or observation.source_id != source_id
        or observation.source_uri != source_uri
        or observation.known_at != known_at
        or observation.media_type != "application/json"
        or artifacts.read(digest) != content
    ):
        raise _missing("frozen_cost_original_mismatch")


def _check_binding(run: ResearchRun, frozen: PlanCostInputs, ref: PlanCostReference) -> None:
    identity = (run.run_id, run.symbol, run.horizon, run.as_of)
    if (
        (frozen.run_id, frozen.symbol, frozen.horizon, frozen.as_of) != identity
        or (ref.run_id, ref.symbol, ref.horizon, ref.as_of) != identity
        or ref.target_end != frozen.target_end
        or ref.manifest_sha256 != frozen.manifest_sha256
    ):
        raise _missing("frozen_cost_identity_mismatch")


def load_plan_cost_inputs(run: ResearchRun, artifacts: ArtifactStore) -> PlanCostInputs:
    try:
        ref = PlanCostReference.model_validate_json(
            canonical_bytes(run.checkpoint.get("plan_cost_inputs"))
        )
        manifest = artifacts.get_observation(ref.artifact_observation_id)
        if manifest is None:
            raise _missing("frozen_cost_original_missing")
        frozen = PlanCostInputs.model_validate_json(artifacts.read(manifest.content_sha256))
        _check_binding(run, frozen, ref)
        _check_original(
            artifacts,
            ref.artifact_observation_id,
            content=canonical_bytes(frozen.model_dump(mode="json")),
            source_id="plan_cost_inputs:" + frozen.manifest_sha256,
            source_uri=_manifest_uri(run.run_id),
            known_at=max(frozen.policy.configured_at, frozen.quote.known_at),
        )
        policy_bytes = canonical_bytes(frozen.policy.model_dump(mode="json"))
        _check_original(
            artifacts,
            ref.policy_observation_id,
            content=policy_bytes,
            source_id=_policy_source(frozen.policy, policy_bytes),
            source_uri=frozen.policy.source_uri,
            known_at=frozen.policy.configured_at,
        )
        _check_original(
            artifacts,
            ref.quote_observation_id,
            content=canonical_bytes(frozen.quote.raw),
            source_id=frozen.quote.source_id,
            source_uri=_quote_uri(frozen.symbol),
            known_at=frozen.quote.known_at,
        )
        return frozen
    except (ValueError, TypeError, KeyError, DecimalException, OverflowError) as error:
        raise _missing("frozen_cost_input_invalid") from error


def _quote(feature: Feature) -> FundingQuote:
    raw: object = feature.data.get("raw")
    if not isinstance(raw, dict):
        raise _missing("funding_quote_original_missing")
    original = cast(dict[str, JsonValue], raw)
    parsed = funding_data(feature.symbol, original)
    if canonical_bytes(feature.data) != canonical_bytes(parsed):
        raise _missing("funding_quote_fields_mismatch")
    return FundingQuote.model_validate(
        {
            "symbol": feature.symbol,
            "known_at": feature.known_at,
            "source_id": feature.source_id,
            "raw": original,
            "funding_rate": parsed["funding_rate"],
            "funding_time": datetime.fromisoformat(cast(str, parsed["funding_time"])),
            "next_funding_time": datetime.fromisoformat(cast(str, parsed["next_funding_time"])),
        }
    )


def _preparing(context: StageContext) -> None:
    run = context.run
    owner = context.get_attempt(context.attempt_id)
    if (
        run.stage is not ResearchStage.PREPARE
        or run.state is not ResearchState.RUNNING
        or owner.stage is not ResearchStage.PREPARE
        or owner.status != "executing"
    ):
        raise _missing("cost_freeze_requires_prepare")


class PlanCostFreezer:
    def __init__(
        self, features: FeatureStore, artifacts: ArtifactStore, policy: PaperCostPolicy
    ) -> None:
        self.features, self.artifacts = features, artifacts
        self.policy = PaperCostPolicy.model_validate(policy.model_dump(mode="python"))

    def __call__(self, context: StageContext) -> None:
        if "plan_cost_inputs" in context.run.checkpoint:
            frozen = load_plan_cost_inputs(context.run, self.artifacts)
            if frozen.policy != self.policy:
                raise _missing("frozen_cost_policy_mismatch")
            return
        _preparing(context)
        frozen = self._collect(context.run)
        policy_bytes = canonical_bytes(frozen.policy.model_dump(mode="json"))
        policy_original = self.artifacts.put(
            policy_bytes,
            source_id=_policy_source(frozen.policy, policy_bytes),
            source_uri=frozen.policy.source_uri,
            known_at=frozen.policy.configured_at,
            media_type="application/json",
        )
        quote_original = self.artifacts.put(
            canonical_bytes(frozen.quote.raw),
            source_id=frozen.quote.source_id,
            source_uri=_quote_uri(frozen.symbol),
            known_at=frozen.quote.known_at,
            media_type="application/json",
        )
        manifest = self.artifacts.put(
            canonical_bytes(frozen.model_dump(mode="json")),
            source_id="plan_cost_inputs:" + frozen.manifest_sha256,
            source_uri=_manifest_uri(frozen.run_id),
            known_at=max(frozen.policy.configured_at, frozen.quote.known_at),
            media_type="application/json",
        )
        ref = PlanCostReference(
            run_id=frozen.run_id,
            symbol=frozen.symbol,
            horizon=frozen.horizon,
            as_of=frozen.as_of,
            target_end=frozen.target_end,
            manifest_sha256=frozen.manifest_sha256,
            artifact_observation_id=manifest.observation_id,
            policy_observation_id=policy_original.observation_id,
            quote_observation_id=quote_original.observation_id,
        )
        context.save_checkpoint(
            {
                **context.run.checkpoint,
                "plan_cost_inputs": cast(dict[str, JsonValue], ref.model_dump(mode="json")),
            }
        )

    def _collect(self, run: ResearchRun) -> PlanCostInputs:
        try:
            hours = horizon_hours(parse_horizon(run.horizon))
            rows = [
                row
                for row in self.features.get_features_as_of(
                    run.symbol, run.as_of, ["funding_quote"]
                )
                if row.known_at < run.as_of
            ]
            if not rows:
                raise _missing("funding_quote_missing")
            latest = max(row.known_at for row in rows)
            quotes = [_quote(row) for row in rows if row.known_at == latest]
            if any(item != quotes[0] for item in quotes[1:]):
                raise _missing("ambiguous_funding_quote")
            return PlanCostInputs.model_validate(
                {
                    "run_id": run.run_id,
                    "symbol": run.symbol,
                    "horizon": run.horizon,
                    "as_of": run.as_of,
                    "target_end": run.as_of + timedelta(hours=hours),
                    "policy": self.policy.model_dump(mode="python"),
                    "quote": quotes[0].model_dump(mode="python"),
                }
            )
        except (
            ValidationError,
            ValueError,
            TypeError,
            KeyError,
            DecimalException,
            OverflowError,
        ) as error:
            raise _missing("invalid_cost_input") from error
