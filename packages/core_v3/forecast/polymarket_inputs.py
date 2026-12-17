"""只读反查实际原件及完整HTTP录制；不能在历史读取中获取当前报价。"""

import base64
import hashlib
from datetime import datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

import httpx

from packages.core_v3.forecast.base_rate_models import utc
from packages.core_v3.forecast.polymarket_book import parse_book
from packages.core_v3.forecast.polymarket_models import (
    AnchorPolicy,
    CaptureManifest,
    PolymarketAnchor,
    PolymarketBook,
    PolymarketMarket,
    SourceRecord,
    bad,
    sha,
    unavailable,
)
from packages.core_v3.forecast.polymarket_parser import parse_market

if TYPE_CHECKING:
    from packages.core_v3.forecast.polymarket_store import PolymarketStore


def source_body(store: "PolymarketStore", source: SourceRecord, cassette_id: str) -> bytes:
    source = SourceRecord.model_validate(source.model_dump(mode="python", warnings="error"))
    if source.source_id != f"polymarket:http:{cassette_id}:{source.sequence}":
        raise bad("polymarket_source_recording_identity")
    observation = store.artifacts.get_observation(source.observation_id)
    if observation is None:
        raise unavailable("polymarket_source_original_missing")
    body = store.artifacts.read(observation.content_sha256)
    if (
        observation.content_sha256,
        observation.source_id,
        observation.source_uri,
        observation.known_at,
        observation.media_type,
    ) != (
        source.content_sha256,
        source.source_id,
        source.source_uri,
        source.received_at,
        source.media_type,
    ) or len(body) != source.byte_length:
        raise bad("polymarket_source_metadata_changed")
    exchange = store.cassettes.load(cassette_id, source.sequence)
    if (
        exchange.request.method != "GET"
        or exchange.request.url != source.source_uri
        or exchange.request.body_b64 != ""
        or exchange.error is not None
        or exchange.response is None
    ):
        raise bad("polymarket_source_cassette_mismatch")
    wire = base64.b64decode(exchange.response.body_b64, validate=True)
    response = httpx.Response(
        exchange.response.status, headers=exchange.response.headers, content=wire
    )
    if (
        hashlib.sha256(wire).hexdigest() != source.wire_sha256
        or wire != body
        or response.status_code != source.status_code
        or response.headers.get("content-type", "application/octet-stream") != source.media_type
    ):
        raise bad("polymarket_source_response_changed")
    return response.content


def validate_quotes(
    market: PolymarketMarket,
    books: tuple[PolymarketBook, ...],
    policy: AnchorPolicy,
    sources: tuple[SourceRecord, ...],
    *,
    as_of: datetime,
) -> None:
    as_of = utc(as_of)
    if (
        not market.active
        or market.closed
        or not market.enable_order_book
        or as_of >= market.end_date
        or market.updated_at > sources[0].received_at
        or as_of - market.updated_at > timedelta(seconds=policy.max_metadata_age_seconds)
    ):
        raise unavailable("polymarket_market_not_current")
    if tuple(book.asset_id for book in books) != tuple(item.asset_id for item in market.outcomes):
        raise bad("polymarket_outcome_order_mismatch")
    for book, source in zip(books, sources[1:], strict=True):
        if (
            book.timestamp > source.received_at
            or source.received_at > as_of
            or as_of - book.timestamp > timedelta(seconds=policy.max_quote_age_seconds)
            or Decimal(book.spread) > Decimal(policy.max_spread)
            or min(Decimal(book.bid_size), Decimal(book.ask_size))
            < Decimal(policy.minimum_best_level_size)
        ):
            raise unavailable("polymarket_quote_policy_not_met")
    if max(b.timestamp for b in books) - min(b.timestamp for b in books) > timedelta(
        seconds=policy.max_inter_outcome_skew_seconds
    ):
        raise unavailable("polymarket_inter_outcome_skew")


def reconstruct(
    store: "PolymarketStore", manifest: CaptureManifest, *, as_of: datetime
) -> tuple[PolymarketMarket, tuple[PolymarketBook, ...]]:
    if manifest.status != "complete":
        raise unavailable("polymarket_latest_capture_failed")
    if not manifest.sources:
        raise bad("polymarket_source_coverage_missing")
    first = manifest.sources[0]
    if (
        first.role != "metadata"
        or first.asset_id is not None
        or first.sequence != 0
        or first.status_code != 200
        or first.source_uri != f"https://gamma-api.polymarket.com/markets/{manifest.market_id}"
    ):
        raise bad("polymarket_metadata_request_identity")
    market = parse_market(
        source_body(store, first, manifest.cassette_id), market_id=manifest.market_id
    )
    if len(manifest.sources) != len(market.outcomes) + 1:
        raise bad("polymarket_source_coverage_missing")
    books: list[PolymarketBook] = []
    for sequence, (source, outcome) in enumerate(
        zip(manifest.sources[1:], market.outcomes, strict=True), start=1
    ):
        if (
            source.role != "book"
            or source.asset_id != outcome.asset_id
            or source.sequence != sequence
            or source.status_code != 200
            or source.source_uri != f"https://clob.polymarket.com/book?token_id={outcome.asset_id}"
        ):
            raise bad("polymarket_book_request_identity")
        books.append(
            parse_book(
                source_body(store, source, manifest.cassette_id),
                market=market,
                asset_id=outcome.asset_id,
            )
        )
    return market, tuple(books)


def load_polymarket_anchor(
    store: "PolymarketStore", observation_id: str, *, as_of: datetime, policy_observation_id: str
) -> PolymarketAnchor:
    as_of = utc(as_of)
    manifest = store.manifest(observation_id)
    rows = [
        r
        for r in store.features.get_features_as_of(manifest.market_id, as_of, ["polymarket_anchor"])
        if r.known_at < as_of and r.data.get("observation_id") == observation_id
    ]
    digest = sha(manifest.model_dump(mode="json"))
    expected = {
        "observation_id": observation_id,
        "content_sha256": digest,
        "status": manifest.status,
        "policy_observation_id": manifest.policy_observation_id,
    }
    if (
        len(rows) != 1
        or rows[0].data != expected
        or rows[0].source_id != "polymarket:snapshot:" + digest
        or rows[0].known_at < manifest.captured_at
        or manifest.policy_observation_id != policy_observation_id
    ):
        raise unavailable("polymarket_snapshot_not_known_or_policy_changed")
    policy = store.policy(
        policy_observation_id,
        as_of=manifest.sources[0].received_at if manifest.sources else manifest.captured_at,
    )
    market, books = reconstruct(store, manifest, as_of=as_of)
    validate_quotes(market, books, policy, manifest.sources, as_of=as_of)
    return PolymarketAnchor(
        market=market,
        books=books,
        known_at=rows[0].known_at,
        snapshot_observation_id=observation_id,
        policy_observation_id=policy_observation_id,
    )
