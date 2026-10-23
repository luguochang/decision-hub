"""只从冻结信息集反查真实特征与原件，不以晚到数据替换研究输入。"""

import json
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import quote

from pydantic import ValidationError

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.prepared import PreparedFeature, PreparedInformationSet
from packages.core_v3.research.state_machine import ResearchRun


def insufficient(reason: str) -> CoreError:
    return CoreError(ErrorCode.EVIDENCE_INSUFFICIENT, "证据无法通过本地来源核验。", reason=reason)


def canonical(value: object) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


@dataclass(frozen=True)
class EvidenceSource:
    source_id: str
    known_at: datetime
    artifact_observation_id: str
    material: str


def load_prepared(run: ResearchRun) -> PreparedInformationSet:
    try:
        prepared = PreparedInformationSet.model_validate_json(
            canonical(run.checkpoint.get("prepared"))
        )
        if (
            (prepared.run_id, prepared.symbol, prepared.horizon, prepared.as_of)
            != (run.run_id, run.symbol, run.horizon, run.as_of)
            or prepared.missing_feature_types
            or not prepared.features
        ):
            raise insufficient("prepared_identity_or_inputs_invalid")
        return prepared
    except (ValidationError, ValueError, TypeError) as error:
        raise insufficient("prepared_checkpoint_invalid") from error


def _web_source(item: PreparedFeature, artifacts: ArtifactStore) -> EvidenceSource:
    identifier, url = item.data.get("artifact_observation_id"), item.data.get("url")
    if not isinstance(identifier, str) or not isinstance(url, str):
        raise insufficient("web_original_reference_missing")
    observation = artifacts.get_observation(identifier)
    if observation is None or (
        observation.source_id != item.source_id
        or observation.known_at != item.known_at
        or observation.source_uri != url
    ):
        raise insufficient("web_original_identity_mismatch")
    try:
        material = artifacts.read(observation.content_sha256).decode("utf-8")
    except UnicodeError as error:
        raise insufficient("web_original_not_utf8") from error
    return EvidenceSource(item.source_id, item.known_at, observation.observation_id, material)


def _feature_source(item: PreparedFeature, artifacts: ArtifactStore) -> EvidenceSource:
    material = canonical(item.model_dump(mode="json"))
    observation = artifacts.put(
        material.encode("utf-8"),
        source_id=item.source_id,
        source_uri=(
            f"feature-store://{item.symbol}/{item.feature_type}/" + quote(item.source_id, safe="")
        ),
        known_at=item.known_at,
        media_type="application/json",
    )
    return EvidenceSource(item.source_id, item.known_at, observation.observation_id, material)


def sources_for_run(
    run: ResearchRun, store: FeatureStore, artifacts: ArtifactStore
) -> tuple[PreparedInformationSet, dict[str, EvidenceSource]]:
    prepared = load_prepared(run)
    rows = store.get_features_as_of(
        run.symbol, run.as_of, sorted({item.feature_type for item in prepared.features})
    )
    actual = {
        (row.feature_type, row.source_id, row.known_at): PreparedFeature.model_validate(
            {
                "feature_type": row.feature_type,
                "symbol": row.symbol,
                "known_at": row.known_at,
                "data": row.data,
                "source_id": row.source_id,
            }
        )
        for row in rows
    }
    sources: dict[str, EvidenceSource] = {}
    observed: dict[tuple[str, datetime], str] = {}
    for item in prepared.features:
        current = actual.get((item.feature_type, item.source_id, item.known_at))
        if current is None or canonical(current.model_dump(mode="json")) != canonical(
            item.model_dump(mode="json")
        ):
            raise insufficient("frozen_feature_not_found_or_changed")
        source = (
            _web_source(item, artifacts)
            if item.feature_type == "web_search"
            else _feature_source(item, artifacts)
        )
        identity = source.source_id, source.known_at
        if identity in observed and observed[identity] != source.material:
            raise insufficient("ambiguous_source_identifier")
        observed[identity] = source.material
        previous = sources.get(source.source_id)
        if (
            previous is None
            or source.known_at > previous.known_at
            or (
                source.known_at == previous.known_at
                and source.artifact_observation_id < previous.artifact_observation_id
            )
        ):
            sources[source.source_id] = source
    return prepared, sources
