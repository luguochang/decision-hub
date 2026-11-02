"""Bounded public OKX realized funding capture; no retries or historical PIT claims."""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, cast
from urllib.parse import urlencode

import httpx

from packages.kernel.decision_hub_kernel.ports.positioning_full import FundingObservationV1
from packages.provider_adapters.research.raw_capture import CapturingAsyncClient, RawBodyArchive

_BASE = "https://www.okx.com/api/v5/public/funding-rate-history"


def _symbol(symbol: str) -> str:
    if symbol not in ("BTCUSDT", "ETHUSDT"):
        raise ValueError("positioning_funding_symbol_invalid")
    return symbol.removesuffix("USDT") + "-USDT-SWAP"


def _json(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _write(path: Path, raw: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name("." + uuid.uuid4().hex + ".tmp")
    temporary.write_bytes(raw)
    os.replace(temporary, path)


def parse_history(
    raw: bytes,
    *,
    symbol: str,
    fetched_at: datetime,
) -> tuple[FundingObservationV1, ...]:
    inst = _symbol(symbol)
    if fetched_at.utcoffset() is None:
        raise ValueError("positioning_funding_timezone_required")
    body = json.loads(raw)
    if not isinstance(body, dict):
        raise ValueError("positioning_funding_history_payload_invalid")
    records = body.get("data")
    if body.get("code") != "0" or not isinstance(records, list) or len(records) > 300:
        raise ValueError("positioning_funding_history_payload_invalid")
    parsed: list[tuple[datetime, Decimal, dict[str, str]]] = []
    for record in records:
        try:
            at = datetime.fromtimestamp(int(record["fundingTime"]) / 1000, UTC)
            rate = Decimal(record["realizedRate"])
            if record["instId"] != inst or at > fetched_at or not rate.is_finite():
                raise ValueError("positioning_funding_history_record_invalid")
            fields = {str(key): str(value) for key, value in record.items()}
        except (KeyError, TypeError, ArithmeticError) as error:
            raise ValueError("positioning_funding_history_record_invalid") from error
        parsed.append((at, rate, fields))
    parsed.sort(key=lambda row: row[0])
    if len({row[0] for row in parsed}) != len(parsed):
        raise ValueError("positioning_funding_history_duplicate_period")
    result = []
    for index, (at, rate, fields) in enumerate(parsed):
        neighbor = parsed[index - 1][0] if index > 0 else parsed[1][0] if len(parsed) > 1 else None
        interval = abs((at - neighbor).total_seconds()) if neighbor is not None else None
        cadence = 28800 if interval is not None and abs(interval - 28800) <= 30 else None
        fields["cadence_basis"] = "adjacent_settlement_times" if cadence else "unverified"
        result.append(
            FundingObservationV1(
                symbol=cast(Literal["BTCUSDT", "ETHUSDT"], symbol),
                venue="okx",
                kind="reference",
                rate=rate,
                period_end=at,
                available_at=fetched_at,
                cadence_seconds=cadence,
                settlement_at=at,
                source_url=_BASE,
                raw_sha256=hashlib.sha256(raw).hexdigest(),
                raw_fields=fields,
            )
        )
    return tuple(result)


class OkxFundingHistory:
    def __init__(
        self,
        root: Path,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        proxy: str | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.root, self.transport, self.proxy = root, transport, proxy
        self.clock = clock or (lambda: datetime.now(UTC))
        self.archive = RawBodyArchive(root / "raw")

    def load(self, symbol: str) -> tuple[FundingObservationV1, ...]:
        _symbol(symbol)
        folder = self.root / symbol
        pointer = folder / "latest.json"
        if not pointer.exists():
            return ()
        meta = json.loads(pointer.read_bytes())
        if Path(meta["file"]).name != meta["file"] or not meta["file"].endswith(".json"):
            raise ValueError("positioning_funding_history_path_invalid")
        raw = (folder / meta["file"]).read_bytes()
        if hashlib.sha256(raw).hexdigest() != meta["sha256"]:
            raise ValueError("positioning_funding_history_sha256_mismatch")
        body = json.loads(raw)
        if body["schema_version"] != "okx-funding-history.v1" or body["symbol"] != symbol:
            raise ValueError("positioning_funding_history_identity_invalid")
        rows = tuple(FundingObservationV1.model_validate(row) for row in body["observations"])
        if any(
            row.symbol != symbol or row.venue != "okx" or row.kind != "reference" for row in rows
        ):
            raise ValueError("positioning_funding_history_identity_invalid")
        for digest in {row.raw_sha256 for row in rows}:
            self.archive.read("raw://sha256/" + digest)
        return rows

    def _save(self, symbol: str, rows: Sequence[FundingObservationV1]) -> str:
        raw = _json(
            dict(
                schema_version="okx-funding-history.v1",
                symbol=symbol,
                observations=[row.model_dump(mode="json") for row in rows],
            )
        )
        digest = hashlib.sha256(raw).hexdigest()
        path = self.root / symbol / (digest + ".json")
        if path.exists() and path.read_bytes() != raw:
            raise ValueError("positioning_funding_history_immutable_conflict")
        if not path.exists():
            _write(path, raw)
        _write(path.parent / "latest.json", _json(dict(file=path.name, sha256=digest)))
        return digest

    async def _fetch(
        self,
        symbol: str,
        limit: int,
    ) -> tuple[tuple[FundingObservationV1, ...], dict[str, Any]]:
        url = _BASE + "?" + urlencode(dict(instId=_symbol(symbol), limit=limit))
        started = self.clock()
        receipt: dict[str, Any] = dict(
            symbol=symbol,
            url=url,
            limit=limit,
            attempts=1,
            started_at=started.isoformat(),
            status="failed",
            row_count=0,
        )
        try:
            async with CapturingAsyncClient(
                timeout=10, trust_env=False, proxy=self.proxy, transport=self.transport
            ) as client:
                response = await client.get(url)
            fetched = self.clock()
            digest, ref = self.archive.put(response.content)
            receipt.update(
                completed_at=fetched.isoformat(),
                http_status=response.status_code,
                raw_sha256=digest,
                raw_ref=ref,
                byte_count=len(response.content),
            )
            response.raise_for_status()
            rows = parse_history(response.content, symbol=symbol, fetched_at=fetched)
            if len(rows) > limit:
                raise ValueError("positioning_funding_history_request_limit_exceeded")
            receipt.update(status="captured", row_count=len(rows))
            return rows, receipt
        except (httpx.HTTPError, ValueError, TypeError, KeyError) as error:
            receipt.update(completed_at=self.clock().isoformat(), error=type(error).__name__)
            return (), receipt

    async def bootstrap(self, symbol: str) -> dict[str, Any]:
        _symbol(symbol)
        path = self.root / symbol / "bootstrap-receipt.json"
        if path.exists():
            raise ValueError("positioning_funding_bootstrap_already_attempted")
        _write(
            path,
            _json(
                dict(
                    status="attempted",
                    symbol=symbol,
                    attempted_at=self.clock().isoformat(),
                    limit=300,
                )
            ),
        )
        rows, receipt = await self._fetch(symbol, 300)
        if receipt["status"] == "captured":
            receipt["store_sha256"] = self._save(symbol, rows)
        _write(path, _json(receipt))
        return receipt

    async def update(
        self,
        symbol: str,
        *,
        as_of: datetime,
    ) -> tuple[tuple[FundingObservationV1, ...], list[str]]:
        if as_of.utcoffset() is None:
            raise ValueError("positioning_funding_timezone_required")
        before = self.load(symbol)
        rows, receipt = await self._fetch(symbol, 2)
        name = "update-" + uuid.uuid4().hex + ".json"
        _write(self.root / symbol / "receipts" / name, _json(receipt))
        if receipt["status"] != "captured":
            return before, ["funding_okx_update_failed:" + str(receipt.get("error"))]
        values = {row.period_end: row for row in before}
        for row in rows:
            old = values.get(row.period_end)
            if old is not None and old.rate != row.rate:
                return before, ["funding_okx_history_identity_conflict"]
            if old is None:
                values[row.period_end] = row
        merged = tuple(values[at] for at in sorted(values) if at >= as_of - timedelta(days=92))
        self._save(symbol, merged)
        return merged, []
