"""固定公开GET、无重试；原始HTTP和body先耐久落盘再作领域解释。"""

import base64
import hashlib
from collections.abc import Callable
from uuid import uuid4

import httpx

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.polymarket_book import parse_book
from packages.core_v3.forecast.polymarket_inputs import validate_quotes
from packages.core_v3.forecast.polymarket_models import (
    AnchorPolicy,
    PolymarketBook,
    SourceRecord,
    bad,
    unavailable,
)
from packages.core_v3.forecast.polymarket_parser import parse_market
from packages.core_v3.forecast.polymarket_store import CaptureReceipt, PolymarketStore
from packages.core_v3.research.cassette import RecordingTransport


class PolymarketCapture:
    def __init__(
        self,
        store: PolymarketStore,
        *,
        timeout_seconds: float,
        transport_factory: Callable[[], httpx.BaseTransport] | None = None,
    ) -> None:
        if isinstance(timeout_seconds, bool) or not 0 < timeout_seconds < float("inf"):
            raise ValueError("必须显式配置有限正超时，无重试。")
        self.store, self.timeout = store, timeout_seconds
        self.transport_factory = transport_factory or (lambda: httpx.HTTPTransport(retries=0))

    def _get(
        self,
        client: httpx.Client,
        url: str,
        cassette_id: str,
        sources: list[SourceRecord],
        *,
        role: str,
        asset_id: str | None,
    ) -> bytes:
        with client.stream("GET", url) as response:
            received = self.store.now()
            sequence = len(sources)
            source_id = f"polymarket:http:{cassette_id}:{sequence}"
            media = response.headers.get("content-type", "application/octet-stream")
            exchange = self.store.cassettes.load(cassette_id, sequence)
            if exchange.response is None:
                raise bad("polymarket_recorded_response_missing")
            wire = base64.b64decode(exchange.response.body_b64, validate=True)
            original = self.store.artifacts.put(
                wire, source_id=source_id, source_uri=url, known_at=received, media_type=media
            )
            archived = self.store.now()
            sources.append(
                SourceRecord(
                    role=role,
                    asset_id=asset_id,
                    observation_id=original.observation_id,
                    content_sha256=original.content_sha256,
                    wire_sha256=hashlib.sha256(wire).hexdigest(),
                    byte_length=len(wire),
                    source_id=source_id,
                    source_uri=url,
                    media_type=media,
                    status_code=response.status_code,
                    sequence=sequence,
                    received_at=received,
                    archived_at=archived,
                )
            )
            if response.status_code != 200:
                raise unavailable("polymarket_http_status")
            return response.read()

    def _collect(
        self, market_id: str, cassette_id: str, sources: list[SourceRecord], policy: AnchorPolicy
    ) -> None:
        transport = RecordingTransport(self.store.cassettes, cassette_id, self.transport_factory())
        with httpx.Client(
            transport=transport, trust_env=False, follow_redirects=False, timeout=self.timeout
        ) as client:
            body = self._get(
                client,
                f"https://gamma-api.polymarket.com/markets/{market_id}",
                cassette_id,
                sources,
                role="metadata",
                asset_id=None,
            )
            market = parse_market(body, market_id=market_id)
            books: list[PolymarketBook] = []
            for outcome in market.outcomes:
                body = self._get(
                    client,
                    f"https://clob.polymarket.com/book?token_id={outcome.asset_id}",
                    cassette_id,
                    sources,
                    role="book",
                    asset_id=outcome.asset_id,
                )
                books.append(parse_book(body, market=market, asset_id=outcome.asset_id))
            validate_quotes(market, tuple(books), policy, tuple(sources), as_of=self.store.now())

    def capture(self, market_id: str, *, policy_observation_id: str) -> CaptureReceipt:
        if not market_id.isascii() or not market_id.isdigit() or int(market_id) <= 0:
            raise bad("polymarket_market_id_invalid")
        policy = self.store.policy(policy_observation_id, as_of=self.store.now())
        cassette_id = "polymarket-public:" + str(uuid4())
        sources: list[SourceRecord] = []
        try:
            self._collect(market_id, cassette_id, sources, policy)
            return self.store.save(
                market_id, cassette_id, policy_observation_id, tuple(sources), status="complete"
            )
        except CoreError as error:
            reason = error.context.get("reason")
            self.store.save(
                market_id,
                cassette_id,
                policy_observation_id,
                tuple(sources),
                status="invalid"
                if error.code is ErrorCode.STAGE_TRANSITION_INVALID
                else "source_error",
                error_code=error.code.value,
                error_reason=reason if isinstance(reason, str) else "source_unavailable",
            )
            raise
        except httpx.RequestError as error:
            self.store.save(
                market_id,
                cassette_id,
                policy_observation_id,
                tuple(sources),
                status="source_error",
                error_code=type(error).__name__,
                error_reason="http_transport_error",
            )
            raise
