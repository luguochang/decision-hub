"""原件完成后追加时点索引；读取不采集、不补建缺失原件。"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from packages.core_v3.feature_store.storage import Feature, FeatureStore
from packages.core_v3.forecast.base_rate_models import utc
from packages.core_v3.forecast.polymarket_models import (
    AnchorPolicy,
    CaptureManifest,
    PolymarketAnchor,
    SourceRecord,
    bad,
    canonical,
    sha,
    unavailable,
)
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.cassette import CassetteStore


@dataclass(frozen=True)
class CaptureReceipt:
    observation_id: str
    cassette_id: str
    known_at: datetime
    status: str


class PolymarketStore:
    def __init__(
        self,
        features: FeatureStore,
        artifacts: ArtifactStore,
        cassettes: CassetteStore,
        *,
        clock: Callable[[], datetime],
    ) -> None:
        if features.db_path != artifacts.db_path or features.db_path != cassettes.db_path:
            raise ValueError("预测市场所有存储必须使用同一显式数据库。")
        self.features, self.artifacts, self.cassettes = features, artifacts, cassettes
        self.clock = clock
        self.last_clock: datetime | None = None

    def now(self) -> datetime:
        instant = utc(self.clock())
        if self.last_clock is not None and instant < self.last_clock:
            raise bad("polymarket_clock_reversed")
        self.last_clock = instant
        return instant

    def register_policy(self, policy: AnchorPolicy) -> str:
        policy = AnchorPolicy.model_validate(policy.model_dump(mode="python", warnings="error"))
        started = self.now()
        if policy.configured_at > started:
            raise bad("polymarket_policy_future")
        body = policy.model_dump(mode="json")
        original = self.artifacts.put(
            canonical(body),
            source_id="polymarket:policy:" + sha(body),
            source_uri="polymarket-policy://" + policy.policy_id,
            known_at=started,
            media_type="application/json",
        )
        durable = self.now()
        self.features.write_features(
            [
                Feature(
                    "polymarket_policy",
                    policy.policy_id,
                    durable,
                    {
                        "observation_id": original.observation_id,
                        "content_sha256": original.content_sha256,
                    },
                    "polymarket:policy:" + sha(body),
                )
            ]
        )
        return original.observation_id

    def policy(self, observation_id: str, *, as_of: datetime) -> AnchorPolicy:
        observation = self.artifacts.get_observation(observation_id)
        if observation is None:
            raise unavailable("polymarket_policy_missing")
        body = self.artifacts.read(observation.content_sha256)
        try:
            policy = AnchorPolicy.model_validate_json(body)
            data = policy.model_dump(mode="json")
            if (
                canonical(data) != body
                or observation.media_type != "application/json"
                or observation.source_uri != "polymarket-policy://" + policy.policy_id
                or observation.source_id != "polymarket:policy:" + sha(data)
                or policy.configured_at > observation.known_at
                or observation.known_at >= utc(as_of)
            ):
                raise ValueError("政策身份/时钟不一致。")
            rows = self.features.get_features_as_of(policy.policy_id, as_of, ["polymarket_policy"])
            expected = {
                "observation_id": observation_id,
                "content_sha256": observation.content_sha256,
            }
            if not any(
                row.known_at < as_of
                and row.known_at >= observation.known_at
                and row.source_id == observation.source_id
                and row.data == expected
                for row in rows
            ):
                raise unavailable("polymarket_policy_not_durable_before_cutoff")
            return policy
        except (ValueError, TypeError) as error:
            raise bad("polymarket_policy_invalid") from error

    def save(
        self,
        market_id: str,
        cassette_id: str,
        policy_observation_id: str,
        sources: tuple[SourceRecord, ...],
        *,
        status: Literal["complete", "source_error", "invalid"],
        error_code: str | None = None,
        error_reason: str | None = None,
    ) -> CaptureReceipt:
        manifest = CaptureManifest(
            market_id=market_id,
            cassette_id=cassette_id,
            policy_observation_id=policy_observation_id,
            captured_at=self.now(),
            sources=sources,
            status=status,
            error_code=error_code,
            error_reason=error_reason,
        )
        data = manifest.model_dump(mode="json")
        digest = sha(data)
        original = self.artifacts.put(
            canonical(data),
            source_id="polymarket:snapshot:" + digest,
            source_uri=f"polymarket-snapshot://{market_id}/{digest}",
            known_at=manifest.captured_at,
            media_type="application/json",
        )
        durable = self.now()
        self.features.write_features(
            [
                Feature(
                    "polymarket_anchor",
                    market_id,
                    durable,
                    {
                        "observation_id": original.observation_id,
                        "content_sha256": digest,
                        "status": status,
                        "policy_observation_id": policy_observation_id,
                    },
                    "polymarket:snapshot:" + digest,
                )
            ]
        )
        return CaptureReceipt(original.observation_id, cassette_id, durable, status)

    def manifest(self, observation_id: str) -> CaptureManifest:
        observation = self.artifacts.get_observation(observation_id)
        if observation is None:
            raise unavailable("polymarket_snapshot_missing")
        body = self.artifacts.read(observation.content_sha256)
        try:
            result = CaptureManifest.model_validate_json(body)
            digest = sha(result.model_dump(mode="json"))
            if (
                canonical(result.model_dump(mode="json")) != body
                or observation.media_type != "application/json"
                or observation.source_id != "polymarket:snapshot:" + digest
                or observation.source_uri != f"polymarket-snapshot://{result.market_id}/{digest}"
                or observation.known_at != result.captured_at
            ):
                raise ValueError("快照原件身份不一致。")
            return result
        except (ValueError, TypeError) as error:
            raise bad("polymarket_snapshot_invalid") from error

    def load_exact(
        self, observation_id: str, *, as_of: datetime, policy_observation_id: str
    ) -> PolymarketAnchor:
        from packages.core_v3.forecast.polymarket_inputs import load_polymarket_anchor

        return load_polymarket_anchor(
            self, observation_id, as_of=as_of, policy_observation_id=policy_observation_id
        )

    def get_as_of(
        self, market_id: str, *, as_of: datetime, policy_observation_id: str
    ) -> PolymarketAnchor:
        as_of = utc(as_of)
        rows = [
            r
            for r in self.features.get_features_as_of(market_id, as_of, ["polymarket_anchor"])
            if r.known_at < as_of
        ]
        if not rows:
            raise unavailable("polymarket_asof_missing")
        latest = max(row.known_at for row in rows)
        winners = [r for r in rows if r.known_at == latest]
        if len(winners) != 1 or not isinstance(winners[0].data.get("observation_id"), str):
            raise bad("polymarket_current_observation_conflict")
        return self.load_exact(
            winners[0].data["observation_id"],
            as_of=as_of,
            policy_observation_id=policy_observation_id,
        )
