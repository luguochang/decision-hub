"""Controlled exchange-format bytes via real capture/decoder; no live market claim."""

from __future__ import annotations

import hashlib
import importlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from packages.contracts_py.decision_hub_contracts import ResearchCapabilityQuery
from packages.provider_adapters.research.raw_capture import (
    CaptureBatch,
    RawBodyArchive,
    capture_scope,
)

from .support import adapter


def query(fields: list[str]) -> ResearchCapabilityQuery:
    at = datetime.now(UTC)
    return ResearchCapabilityQuery.model_validate(
        dict(
            schema_version="research-capability-query.v1",
            request_id="controlled-perp-trade",
            capability_id="market.crypto_derivatives",
            requirement_id="crypto_confirmation",
            query="Read exact price basis",
            target_url=None,
            symbols=["BTC-USDT-SWAP"],
            fields=fields,
            allowed_domains=["okx.com"],
            max_results=2,
            max_cost_usd=0.1,
            research_session_id="controlled-offline-not-native",
            round=1,
            mode="live",
            observed_at=at,
            cutoff_at=at + timedelta(seconds=30),
        )
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("through_gateway", [False, True])
async def test_explicit_swap_trade_returns_exact_capture_and_trade_basis(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, through_gateway: bool
) -> None:
    module = adapter()
    raws: list[bytes] = []
    requests: list[httpx.Request] = []

    async def respond(_transport: Any, request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.url.params["instId"] == "BTC-USDT-SWAP"
        row = dict(
            instType="SWAP",
            instId="BTC-USDT-SWAP",
            last="4000.10",
            bidPx="4000.00",
            askPx="4000.20",
            ts=str(int(datetime.now(UTC).timestamp() * 1000)),
        )
        raw = json.dumps(dict(code="0", data=[row]), separators=(",", ":")).encode()
        raws.append(raw)
        return httpx.Response(
            200, request=request, content=raw, headers={"content-type": "application/json"}
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    persisted: list[dict[str, Any]] = []
    archive = RawBodyArchive(tmp_path / "raw")
    batch = CaptureBatch(
        "research:controlled:request", "controlled-router", archive, persisted.append
    )
    runner = (
        parent_gateway(module.OKXDerivativesResearchAdapter())
        if through_gateway
        else module.OKXDerivativesResearchAdapter()
    )
    with capture_scope(batch):
        result = await runner.execute(query(["perp_trade_price"]))
    assert len(requests) == len(captured_rows(batch)) == len(persisted) == 1
    evidence, fact = result.evidence_candidates[0], result.facts[0]
    assert fact.field == "price" and fact.metric_family == "crypto.derivatives"
    assert fact.value == "4000.10" and fact.attributes["price_basis"] == "trade"
    captured = captured_rows(batch)[0]
    assert captured["body_hash"] == hashlib.sha256(raws[0]).hexdigest()
    assert archive.read(captured["body_ref"]) == raws[0]
    assert captured["adapter_version"] == "okx-perp-public.v1"
    body = json.loads(evidence.excerpt)
    assert (
        body["price_basis"] == "trade"
        and body["perpetual_original"]["body_hash"] == captured["body_hash"]
    )
    trace = json.loads(fact.attributes["perpetual_original_trace_json"])
    assert trace["capture_id"] == captured["capture_id"]
    assert trace["source_ref"]["ref"].startswith("raw-capture:")
    assert trace["source_ref"]["ref"] != evidence.evidence_id
    assert "source_ref" not in body["perpetual_original"]
    assert "received_at" not in body["perpetual_original"]
    assert evidence.content_hash != trace["source_ref"]["hash"]


def parent_gateway(candidate: Any) -> Any:
    from apps.research_mcp.main import compose_capability_adapters, load_capability_manifests
    from packages.kernel.decision_hub_kernel.application.research_evidence import (
        ResearchCapabilityGatewayService,
    )
    from packages.provider_adapters.research import ReplayResearchArchive

    catalog_api: Any = importlib.import_module("packages.workbench_adapters.research_catalog")

    manifests = load_capability_manifests()
    adapters = compose_capability_adapters(
        manifests,
        ReplayResearchArchive({}, {}),
        provider_registry={"adapter://provider/market/okx-public": candidate},
    )
    catalog: dict[str, Any] = catalog_api.research_query_catalog(
        manifests, adapters, {"market.crypto_derivatives"}
    )
    routes = catalog["capabilities"][0]["routes"]
    assert any(
        row["provider_id"] == "okx-public" and "perp_trade_price" in row["fields"] for row in routes
    )
    return ResearchCapabilityGatewayService(
        manifests, adapters, enabled_capabilities={"market.crypto_derivatives"}
    )


@pytest.mark.asyncio
async def test_old_spot_default_fields_never_request_a_swap_trade_ticker(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    module = adapter()
    requests: list[httpx.Request] = []

    async def respond(_transport: Any, request: httpx.Request) -> httpx.Response:
        requests.append(request)
        inst = request.url.params.get("instId", "")
        if request.url.path.endswith("ticker"):
            assert inst == "BTC-USDT"
        row = dict(
            instId=inst,
            last="4000.10",
            vol24h="100",
            markPx="4001",
            idxPx="4000",
            fundingRate="0.0001",
            oiCcy="50",
            ts=str(int(datetime.now(UTC).timestamp() * 1000)),
        )
        return httpx.Response(200, request=request, json=dict(code="0", data=[row]))

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    batch = CaptureBatch(
        "research:legacy:request",
        "controlled-router",
        RawBodyArchive(tmp_path / "raw"),
        discard_capture,
    )
    with capture_scope(batch):
        result = await module.OKXDerivativesResearchAdapter().execute(
            query([]).model_copy(update={"max_results": 20})
        )
    assert len(result.evidence_candidates) == 8
    assert {fact.attributes["provider_field"] for fact in result.facts} == set(
        module.OKXDerivativesResearchAdapter._default_fields
    )
    assert all(
        capture["adapter_version"] == "controlled-router" for capture in captured_rows(batch)
    )
    assert all(fact.attributes.get("price_basis") != "trade" for fact in result.facts)
    assert requests


@pytest.mark.asyncio
async def test_foreign_swap_row_cannot_supply_requested_trade(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    module = adapter()

    async def respond(_transport: Any, request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            request=request,
            json=dict(
                code="0",
                data=[
                    dict(
                        instType="SWAP",
                        instId="ETH-USDT-SWAP",
                        last="4000",
                        bidPx="3999",
                        askPx="4001",
                        ts="1793000000000",
                    )
                ],
            ),
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    batch = CaptureBatch(
        "research:foreign:request",
        "controlled-router",
        RawBodyArchive(tmp_path / "raw"),
        discard_capture,
    )
    with capture_scope(batch), pytest.raises(ValueError, match="instrument_mismatch"):
        await module.OKXDerivativesResearchAdapter().execute(query(["perp_trade_price"]))
    assert len(captured_rows(batch)) == 1


@pytest.mark.asyncio
async def test_explicit_trade_requires_the_real_parent_capture_scope() -> None:
    with pytest.raises(ValueError, match="capture_context_required"):
        await adapter().OKXDerivativesResearchAdapter().execute(query(["perp_trade_price"]))


@pytest.mark.asyncio
async def test_gateway_preserves_unverified_future_provider_clock_without_executable_claim(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    module = adapter()
    provider_ts = str(int((datetime.now(UTC) + timedelta(minutes=1)).timestamp() * 1000))

    async def respond(_transport: Any, request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            request=request,
            json=dict(
                code="0",
                data=[
                    dict(
                        instType="SWAP",
                        instId="BTC-USDT-SWAP",
                        last="4000",
                        bidPx="3999",
                        askPx="4001",
                        ts=provider_ts,
                    )
                ],
            ),
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    batch = CaptureBatch(
        "research:clock:request",
        "controlled-router",
        RawBodyArchive(tmp_path / "raw"),
        discard_capture,
    )
    with capture_scope(batch):
        result = await parent_gateway(module.OKXDerivativesResearchAdapter()).execute(
            query(["perp_trade_price"])
        )
    evidence, fact = result.evidence_candidates[0], result.facts[0]
    assert evidence.published_at is None and fact.published_at is None
    assert fact.attributes["source_clock_status"] == "ahead_unverified"
    assert fact.attributes["provider_timestamp_raw"] == provider_ts
    body = json.loads(evidence.excerpt)
    assert body["source_clock"]["source_clock_status"] == "ahead_unverified"
    assert "adapter_received_at" not in body["source_clock"]
    original = json.loads(fact.attributes["perpetual_original_trace_json"])
    assert original["executable_quote"] is False
    assert int(datetime.fromisoformat(original["provider_observed_at"]).timestamp() * 1000) == int(
        provider_ts
    )
    assert original["received_at"] == captured_rows(batch)[0]["completed_at"].isoformat()
    assert original["recorded_at"] == captured_rows(batch)[0]["recorded_at"].isoformat()


def captured_rows(batch: CaptureBatch) -> list[dict[str, Any]]:
    legacy: Any = batch
    return cast(list[dict[str, Any]], legacy.captures)


def discard_capture(entry: dict[str, Any]) -> None:
    pass


@pytest.mark.asyncio
async def test_legacy_collect_one_preserves_its_original_capture_protocol(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from types import SimpleNamespace

    from .support import load

    original_api = load("packages/kernel/decision_hub_kernel/application/okx_perpetual_source.py")
    from .support import synthetic_fixture

    raw = json.dumps(
        dict(code="0", data=[synthetic_fixture("synthetic-swap-metadata.json")["row"]])
    ).encode()

    async def respond(_transport: Any, request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v5/public/instruments"
        assert request.url.params["instType"] == "SWAP"
        return httpx.Response(200, request=request, content=raw)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    persisted: list[dict[str, Any]] = []
    # Only isolate the existing persistence callback; no Database is constructed.
    source = original_api.OKXPerpetualSource.__new__(original_api.OKXPerpetualSource)
    source.archive = RawBodyArchive(tmp_path / "raw")
    source.lineage = SimpleNamespace(record_capture=persisted.append)
    identity = await source.collect_one(inst_id="BTC-USDT-SWAP", kind="metadata")
    assert len(persisted) == 1 and persisted[0]["capture_id"] == identity
    assert persisted[0]["context_id"].startswith("okx-perp-public.v1:BTC-USDT-SWAP:metadata:")
    assert persisted[0]["adapter_version"] == "okx-perp-public.v1"
    assert source.archive.read(persisted[0]["body_ref"]) == raw


@pytest.mark.asyncio
@pytest.mark.parametrize("future_clock", [False, True])
async def test_identical_raw_bytes_keep_evidence_identity_but_separate_capture_traces(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, future_clock: bool
) -> None:
    module = adapter()
    # Fixed, authored response bytes; two real capture receipts of the same content.
    stamp = (
        str(int((datetime.now(UTC) + timedelta(minutes=1)).timestamp() * 1000))
        if future_clock
        else "1792800000000"
    )
    raw = json.dumps(
        dict(
            code="0",
            data=[
                dict(
                    instType="SWAP",
                    instId="BTC-USDT-SWAP",
                    last="4000",
                    bidPx="3999",
                    askPx="4001",
                    ts=stamp,
                )
            ],
        )
    ).encode()

    async def respond(_transport: Any, request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, request=request, content=raw)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    batch = CaptureBatch(
        "research:dedup:request",
        "controlled-router",
        RawBodyArchive(tmp_path / "raw"),
        discard_capture,
    )
    results: list[Any] = []
    with capture_scope(batch):
        for key in ["repeat-one", "repeat-two"]:
            request = query(["perp_trade_price"]).model_copy(update={"request_id": key})
            results.append(await module.OKXDerivativesResearchAdapter().execute(request))
    first, second = results
    assert first.evidence_candidates[0].content_hash == second.evidence_candidates[0].content_hash
    assert first.evidence_candidates[0].evidence_id == second.evidence_candidates[0].evidence_id
    traces = [
        json.loads(result.facts[0].attributes["perpetual_original_trace_json"])
        for result in results
    ]
    assert traces[0]["capture_id"] != traces[1]["capture_id"]
    assert {trace["capture_id"] for trace in traces} == {
        row["capture_id"] for row in captured_rows(batch)
    }
    assert first.facts[0].payload_hash != second.facts[0].payload_hash
    assert first.facts[0].evidence_id == second.facts[0].evidence_id
