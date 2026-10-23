"""完整日历、TZif 和政策原件共同证明归一化后的事件时刻。"""

import hashlib

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.calendar_models import CalendarFetch, CalendarObservation
from packages.core_v3.feature_store.calendar_parser import parse_calendar
from packages.core_v3.feature_store.calendar_sources import verify_timezone_policy
from packages.core_v3.research.artifacts import ArtifactStore


def mismatch(reason: str) -> CoreError:
    return CoreError(
        ErrorCode.REPLAY_MISMATCH, "事件日历原件、版本或来源证明不一致。", reason=reason
    )


def verify_fetch(fetch: CalendarFetch, artifacts: ArtifactStore) -> None:
    checked = CalendarFetch.model_validate(fetch.model_dump(mode="python", warnings="error"))
    if checked.artifact_observation_id is None:
        return
    original = artifacts.get_observation(checked.artifact_observation_id)
    if (
        original is None
        or original.source_id != checked.source.source_id
        or original.source_uri != checked.source.source_uri
        or original.known_at != checked.received_at
        or original.media_type != "text/html"
    ):
        raise mismatch("calendar_fetch_source_invalid")
    body = artifacts.read(original.content_sha256)
    if hashlib.sha256(body).hexdigest() != checked.response_sha256:
        raise mismatch("calendar_response_hash_invalid")


def verify_observation(observation: CalendarObservation, artifacts: ArtifactStore) -> None:
    try:
        checked = CalendarObservation.model_validate(
            observation.model_dump(mode="python", warnings="error")
        )
        raw = artifacts.get_observation(checked.artifact_observation_id)
        zone = artifacts.get_observation(checked.timezone_observation_id)
        policy = checked.source.timezone_policy
        if (
            raw is None
            or raw.known_at != checked.received_at
            or raw.source_id != checked.source.source_id
            or raw.source_uri != checked.source.source_uri
            or raw.media_type != "text/html"
        ):
            raise mismatch("calendar_observation_source_invalid")
        if (
            zone is None
            or zone.source_id != policy.policy_id
            or zone.known_at != policy.known_at
            or zone.content_sha256 != policy.tzif_sha256
            or zone.media_type != "application/tzif"
            or zone.source_uri != "https://pypi.org/project/tzdata/2026.5/"
        ):
            raise mismatch("calendar_timezone_observation_invalid")
        verify_timezone_policy(checked.source, artifacts)
        parsed = parse_calendar(
            artifacts.read(raw.content_sha256), checked.source, artifacts.read(zone.content_sha256)
        )
        matches = [item for item in parsed if item.row_index == checked.parsed.row_index]
        if matches != [checked.parsed]:
            raise mismatch("calendar_row_reconstruction_invalid")
    except (ValueError, TypeError, CoreError):
        raise mismatch("calendar_observation_proof_invalid") from None
