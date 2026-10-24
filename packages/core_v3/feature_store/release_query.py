"""只读取已经记录的实际值，所有比较仍绑定完整 TE 原响应和确切行。"""

from datetime import datetime

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.consensus_models import (
    FEATURE_TYPE,
    MACRO_SYMBOL,
    EconomicConsensusObservation,
    utc,
)
from packages.core_v3.feature_store.consensus_parser import parse_consensus_row, response_rows
from packages.core_v3.feature_store.consensus_query import verify_consensus_feature
from packages.core_v3.feature_store.release_models import MetricMapping, SourceValue
from packages.core_v3.feature_store.storage import Feature, FeatureStore
from packages.core_v3.research.artifacts import ArtifactStore


def _matches(item: EconomicConsensusObservation, mapping: MetricMapping) -> bool:
    return item.event_id == mapping.provider_event_id and item.metric == mapping.metric


def source_value(item: EconomicConsensusObservation, mapping: MetricMapping) -> SourceValue:
    identity = mapping.identity
    changes: dict[str, object] = {}
    if (
        item.reference != mapping.provider_reference
        or item.reference_date != mapping.provider_reference_date
    ):
        changes["reference_period"] = "unknown"
    if (
        item.seasonal_adjustment != "unknown"
        and item.seasonal_adjustment != identity.seasonal_adjustment
    ):
        changes["seasonal_adjustment"] = item.seasonal_adjustment
    if item.release_stage != "unknown" and item.release_stage != identity.phase:
        changes["phase"] = item.release_stage
    return SourceValue(
        identity=identity.model_copy(update=changes),
        value=None if item.actual is None else item.actual.value,
        observation_id=item.artifact_observation_id,
        known_at=item.known_at,
        scheduled_at=item.scheduled_at,
    )


def read_actual_as_of(
    features: FeatureStore,
    artifacts: ArtifactStore,
    *,
    mapping: MetricMapping,
    as_of: datetime,
) -> tuple[SourceValue, ...]:
    cutoff = utc(as_of)
    found: list[EconomicConsensusObservation] = []
    for row in features.get_features_as_of(MACRO_SYMBOL, cutoff, [FEATURE_TYPE]):
        if row.known_at >= cutoff:
            continue
        item = verify_consensus_feature(row, artifacts)
        if _matches(item, mapping):
            found.append(item)
    if not found:
        return ()
    latest = max(item.known_at for item in found)
    return tuple(source_value(item, mapping) for item in found if item.known_at == latest)


def verify_actual_source(
    value: SourceValue, mapping: MetricMapping, artifacts: ArtifactStore
) -> None:
    original = artifacts.get_observation(value.observation_id)
    if original is None or original.known_at != value.known_at:
        raise CoreError(
            ErrorCode.REPLAY_MISMATCH, "实际值原件不存在。", reason="actual_original_missing"
        )
    matches: list[SourceValue] = []
    for index, row in enumerate(response_rows(artifacts.read(original.content_sha256))):
        if row.get("Ticker") != mapping.metric.ticker:
            continue
        item = parse_consensus_row(
            row,
            mapping.metric,
            known_at=value.known_at,
            source_uri=original.source_uri,
            artifact_observation_id=value.observation_id,
            row_index=index,
        )
        if _matches(item, mapping):
            verify_consensus_feature(
                Feature(
                    FEATURE_TYPE,
                    MACRO_SYMBOL,
                    value.known_at,
                    item.model_dump(mode="json"),
                    item.source_id,
                ),
                artifacts,
            )
            matches.append(source_value(item, mapping))
    if matches != [value]:
        raise CoreError(
            ErrorCode.REPLAY_MISMATCH, "实际值与确切来源行不一致。", reason="actual_proof_invalid"
        )


def actual_known_by(
    features: FeatureStore, artifacts: ArtifactStore, mapping: MetricMapping, now: datetime
) -> bool:
    for row in features.get_features_as_of(MACRO_SYMBOL, now, [FEATURE_TYPE]):
        item = verify_consensus_feature(row, artifacts)
        if _matches(item, mapping) and item.actual is not None:
            return True
    return False
