"""只读重建共识的完整原件证明；当前数据库值不能绕过观察身份和时点。"""

from datetime import datetime

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.consensus_adapter import usable_consensus
from packages.core_v3.feature_store.consensus_models import (
    FEATURE_TYPE,
    MACRO_SYMBOL,
    EconomicConsensusObservation,
    canonical,
    failure,
    utc,
)
from packages.core_v3.feature_store.consensus_parser import parse_consensus_row, response_rows
from packages.core_v3.feature_store.storage import Feature, FeatureStore
from packages.core_v3.research.artifacts import ArtifactStore


def verify_consensus_feature(
    feature: Feature, artifacts: ArtifactStore
) -> EconomicConsensusObservation:
    try:
        item = EconomicConsensusObservation.model_validate_json(canonical(feature.data))
        if (
            feature.feature_type != FEATURE_TYPE
            or feature.symbol != MACRO_SYMBOL
            or feature.source_id != item.source_id
            or utc(feature.known_at) != item.known_at
        ):
            raise ValueError("经济共识特征的身份不一致。")
        original = artifacts.get_observation(item.artifact_observation_id)
        if original is None:
            raise ValueError("经济共识原件观察不存在。")
        if (
            original.source_id != item.source_id
            or original.source_uri != item.source_uri
            or original.known_at != item.known_at
            or original.media_type != "application/json"
        ):
            raise ValueError("经济共识原件来源不一致。")
        rows = response_rows(artifacts.read(original.content_sha256))
        rebuilt = parse_consensus_row(
            rows[item.row_index],
            item.metric,
            known_at=item.known_at,
            source_uri=item.source_uri,
            artifact_observation_id=item.artifact_observation_id,
            row_index=item.row_index,
        )
        if canonical(item.model_dump(mode="json")) != canonical(feature.data) or rebuilt != item:
            raise ValueError("经济共识与来源原文不一致。")
        return rebuilt
    except (ValueError, TypeError, IndexError, KeyError, CoreError):
        raise CoreError(
            ErrorCode.REPLAY_MISMATCH, "经济共识来源证明不一致。", reason="consensus_proof_invalid"
        ) from None


def read_consensus_as_of(
    features: FeatureStore,
    artifacts: ArtifactStore,
    *,
    event_id: str,
    metric_id: str,
    as_of: datetime,
) -> EconomicConsensusObservation:
    try:
        cutoff = utc(as_of)
    except (ValueError, TypeError):
        raise failure("invalid_as_of") from None
    candidates: list[EconomicConsensusObservation] = []
    for feature in features.get_features_as_of(MACRO_SYMBOL, cutoff, [FEATURE_TYPE]):
        if feature.known_at >= cutoff:
            continue
        item = verify_consensus_feature(feature, artifacts)
        if (
            item.event_id == event_id
            and item.metric.metric_id == metric_id
            and item.actual is None
            and item.known_at < item.scheduled_at
        ):
            candidates.append(item)
    if not candidates:
        raise failure("consensus_missing", event_id=event_id, metric_id=metric_id)
    latest = max(candidates, key=lambda item: item.known_at)
    if not usable_consensus(latest):
        raise failure("consensus_missing", event_id=event_id, metric_id=metric_id)
    return latest
