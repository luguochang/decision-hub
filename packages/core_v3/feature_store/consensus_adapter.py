"""录制友好的 TE 共识采集；外部客户端由调用者拥有，失败不自动重试。"""

import hashlib
from collections.abc import Callable
from datetime import UTC, datetime

import httpx

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.consensus_models import (
    FEATURE_TYPE,
    MACRO_SYMBOL,
    TE_ORIGIN,
    ConsensusCollection,
    ConsensusQuery,
    EconomicConsensusObservation,
    digest,
    failure,
    utc,
)
from packages.core_v3.feature_store.consensus_parser import parse_consensus_row, response_rows
from packages.core_v3.feature_store.storage import Feature, FeatureStore
from packages.core_v3.research.artifacts import ArtifactStore


def endpoint(query: ConsensusQuery) -> str:
    return (
        f"{TE_ORIGIN}/calendar/country/united%20states/"
        f"{query.start.isoformat()}/{query.end.isoformat()}"
    )


def usable_consensus(item: EconomicConsensusObservation) -> bool:
    return item.consensus is not None and item.actual is None and item.known_at < item.scheduled_at


class EconomicConsensusAdapter:
    def __init__(
        self,
        features: FeatureStore,
        artifacts: ArtifactStore,
        client: httpx.Client,
        clock: Callable[[], datetime] | None = None,
        *,
        replay: bool = False,
    ) -> None:
        if type(replay) is not bool:
            raise failure("invalid_replay_mode")
        if replay and clock is None:
            raise failure("replay_receipt_clock_required")
        self.features, self.artifacts, self.client = features, artifacts, client
        self.clock = clock if clock is not None else lambda: datetime.now(UTC)
        self.replay = replay

    def collect(self, query: ConsensusQuery) -> ConsensusCollection:
        try:
            checked = ConsensusQuery.model_validate(
                query.model_dump(mode="python", warnings="error")
            )
        except (ValueError, TypeError):
            raise failure("invalid_query") from None
        self._authentication()
        response, known_at = self._request(endpoint(checked))
        body = response.content
        response_sha = hashlib.sha256(body).hexdigest()
        source_uri = endpoint(checked)
        self.artifacts.put(
            body,
            source_id=f"te:response:{digest(checked.model_dump(mode='json'))}",
            source_uri=source_uri,
            known_at=known_at,
            media_type="application/json",
        )
        if not response.is_success:
            raise failure("http_error", status=response.status_code, response_sha256=response_sha)
        try:
            rows = response_rows(body)
            if len(rows) >= 1000:
                raise failure("coverage_truncated", response_sha256=response_sha)
            observations = self._observations(rows, checked, body, known_at, source_uri)
        except (ValueError, TypeError):
            raise failure("invalid_response", response_sha256=response_sha) from None
        if not observations:
            raise failure("requested_metrics_missing", response_sha256=response_sha)
        written = self._write(observations)
        available = {item.metric.metric_id for item in observations if usable_consensus(item)}
        return ConsensusCollection(
            observations=observations,
            written_count=written,
            known_at=known_at,
            response_sha256=response_sha,
            missing_metric_ids=tuple(
                m.metric_id for m in checked.metrics if m.metric_id not in available
            ),
        )

    def _authentication(self) -> None:
        if self.client.params:
            raise failure("client_query_parameters_forbidden")
        credential = self.client.headers.get("Authorization")
        if not self.replay and (not credential or not credential.strip()):
            raise failure("credential_missing")
        if credential and (
            credential.lower().startswith("bearer ") or not credential.isprintable()
        ):
            raise failure("invalid_credential_format")

    def _request(self, uri: str) -> tuple[httpx.Response, datetime]:
        try:
            response = self.client.get(
                uri,
                params={"f": "json"},
                follow_redirects=False,
                headers={"Accept-Encoding": "gzip, deflate"},
            )
            known_at = utc(self.clock())
        except httpx.HTTPError as error:
            raise failure("http_error", exception_type=type(error).__name__) from None
        except (ValueError, TypeError, OverflowError):
            raise failure("invalid_receipt_time") from None
        return response, known_at

    def _observations(
        self,
        rows: list[dict[str, object]],
        query: ConsensusQuery,
        body: bytes,
        known_at: datetime,
        source_uri: str,
    ) -> tuple[EconomicConsensusObservation, ...]:
        metrics = {metric.ticker: metric for metric in query.metrics}
        seen: dict[str, EconomicConsensusObservation] = {}
        for index, row in enumerate(rows):
            ticker = row.get("Ticker")
            if not isinstance(ticker, str) or ticker not in metrics:
                continue
            metric = metrics[ticker]
            item = parse_consensus_row(
                row,
                metric,
                known_at=known_at,
                source_uri=source_uri,
                artifact_observation_id="0" * 64,
                row_index=index,
            )
            if not query.start <= item.scheduled_at.date() <= query.end:
                raise failure("event_outside_query")
            prior = seen.get(item.source_id)
            if prior is not None:
                if prior.row_sha256 != item.row_sha256:
                    raise failure("conflicting_response_rows")
                continue
            observation = self.artifacts.put(
                body,
                source_id=item.source_id,
                source_uri=source_uri,
                known_at=known_at,
                media_type="application/json",
            )
            item = parse_consensus_row(
                row,
                metric,
                known_at=known_at,
                source_uri=source_uri,
                artifact_observation_id=observation.observation_id,
                row_index=index,
            )
            seen[item.source_id] = item
        return tuple(seen.values())

    def _write(self, observations: tuple[EconomicConsensusObservation, ...]) -> int:
        existing = self.features.get_features_as_of(
            MACRO_SYMBOL, observations[0].known_at, [FEATURE_TYPE]
        )
        prior = {(f.source_id, f.known_at): f for f in existing}
        pending: list[Feature] = []
        for item in observations:
            data = item.model_dump(mode="json", warnings="error")
            old = prior.get((item.source_id, item.known_at))
            if old is not None:
                if old.data != data:
                    raise CoreError(
                        ErrorCode.REPLAY_MISMATCH,
                        "同一时点经济共识观察发生冲突。",
                        reason="conflicting_consensus_observation",
                    )
                continue
            pending.append(Feature(FEATURE_TYPE, MACRO_SYMBOL, item.known_at, data, item.source_id))
        return self.features.write_features(pending) if pending else 0
