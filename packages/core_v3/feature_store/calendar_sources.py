"""日历时钟必须使用显式政策和固定 TZif；拒绝本地时间缺口与歧义。"""

import hashlib
from datetime import UTC, datetime
from io import BytesIO
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.calendar_models import CalendarSourceSpec, TimezonePolicy
from packages.core_v3.research.artifacts import ArtifactStore


def unavailable(reason: str, **context: object) -> CoreError:
    return CoreError(ErrorCode.FEATURE_NOT_FOUND, "官方事件日历不可用。", reason=reason, **context)


def pinned_zone(policy: TimezonePolicy, tzif: bytes) -> ZoneInfo:
    try:
        checked = TimezonePolicy.model_validate(policy.model_dump(mode="python", warnings="error"))
        if hashlib.sha256(tzif).hexdigest() != checked.tzif_sha256:
            raise ValueError("时区数据哈希不一致。")
        return ZoneInfo.from_file(BytesIO(tzif), key=checked.zone)
    except (ValueError, TypeError):
        raise unavailable("timezone_database_invalid") from None


def local_to_utc(wall: datetime, zone: ZoneInfo) -> datetime:
    if wall.tzinfo is not None:
        raise unavailable("local_time_requires_declared_zone")
    candidates: set[datetime] = set()
    for fold in (0, 1):
        instant = wall.replace(tzinfo=zone, fold=fold).astimezone(UTC)
        if instant.astimezone(zone).replace(tzinfo=None) == wall:
            candidates.add(instant)
    if len(candidates) != 1:
        raise unavailable("ambiguous_or_nonexistent_local_time")
    return candidates.pop()


def verify_timezone_policy(source: CalendarSourceSpec, artifacts: ArtifactStore) -> None:
    policy = source.timezone_policy
    expected_host = {
        "FED": {"www.federalreserve.gov"},
        "BEA": {"www.bea.gov", "apps.bea.gov"},
        "BLS": {"www.bls.gov"},
    }
    matches = False
    for observation_id in policy.supporting_observation_ids:
        original = artifacts.get_observation(observation_id)
        if original is None or original.known_at > policy.known_at:
            raise unavailable("timezone_policy_proof_missing")
        artifacts.read(original.content_sha256)
        uri = urlsplit(original.source_uri)
        if uri.scheme == "https" and uri.netloc in expected_host[source.agency]:
            matches = True
    if not matches:
        raise unavailable("timezone_source_assignment_unproved")
