"""Private SQLite originals; the public-response transport is explicitly synthetic."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
from datetime import timedelta
from pathlib import Path
from types import ModuleType

import pytest

from packages.kernel.decision_hub_kernel.application import market_path_store
from packages.kernel.decision_hub_kernel.application.market_features import build_market_features
from packages.kernel.decision_hub_kernel.application.market_original_parse import (
    MarketOriginalParse,
)
from packages.kernel.decision_hub_kernel.application.market_risk_data import MarketRiskDataService
from packages.kernel.decision_hub_kernel.decision.path_risk import compute_path_risk
from packages.kernel.decision_hub_kernel.persistence.db import RawCaptureRecord
from packages.kernel.decision_hub_kernel.persistence.risk_records import MarketCandleRecord
from packages.kernel.decision_hub_kernel.ports.market_path import path_hashes, spot_scope
from packages.query_views.market_risk import MarketRiskQuery
from tests.market_risk.test_market_data import NOW, SCOPE, refresh
from tests.market_risk.test_market_data import runtime as market_fixture

ROOT = Path(__file__).resolve().parents[2]
BEFORE = ROOT / (
    "artifacts/market-risk-implementation-20261007/B2/market-capture-url18/before/"
    "packages/kernel/decision_hub_kernel/application/market_path_store.py"
)
BEFORE_SHA = "ef1b4a3b7066029a538ad0a3697a1de07f89ca3e8ad0da5ca686f301d13cf900"


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    yield from market_fixture.__wrapped__(tmp_path, monkeypatch)


def baseline():
    original = BEFORE.read_bytes()
    assert hashlib.sha256(original).hexdigest() == BEFORE_SHA
    module = ModuleType("market_path_store_before_url18")
    module.__package__ = market_path_store.__package__
    exec(compile(original, str(BEFORE), "exec"), module.__dict__)
    return module


def load(store, scope, now):
    end = now.replace(second=0, microsecond=0)
    return store.load(scope, start_at=end - timedelta(hours=24), end_at=end, as_of=now)


def test_complete_dtos_and_two_window_hashes_equal_with_fewer_url_parses(
    runtime, monkeypatch, request
):
    database, original_service, transport, now = runtime
    scopes = (SCOPE, spot_scope("ETH-USDT"))
    service = MarketRiskDataService(
        database,
        original_service.raw_archive,
        original_service.feature_root,
        adapter=original_service.adapter,
        scopes=scopes,
        clock=lambda: now[0],
        enabled=True,
    )
    assert asyncio.run(service.refresh_due()) == 2
    assert len(transport.calls) == 10
    old_module = baseline()
    old_store = old_module.MarketPathStore(database, service.raw_archive, clock=lambda: now[0])
    counts = {"old": 0, "new": 0}

    def counted(which, original):
        def parse(url):
            counts[which] += 1
            return original(url)

        return parse

    monkeypatch.setattr(old_module, "urlsplit", counted("old", old_module.urlsplit))
    monkeypatch.setattr(market_path_store, "urlsplit", counted("new", market_path_store.urlsplit))
    query = MarketRiskQuery(
        database, service.raw_archive.root.parent, enabled=True, clock=service.clock
    )
    for scope in scopes:
        old_bars = load(old_store, scope, now[0])
        before_new = counts["new"]
        bars = load(service.store, scope, now[0])
        # Local parsing covers at most each URL in this freshly selected capture set.
        assert 0 < counts["new"] - before_new <= len(transport.calls)
        assert len(bars) == len(old_bars) == 1440
        assert [bar.model_dump_json() for bar in bars] == [
            bar.model_dump_json() for bar in old_bars
        ]
        feature = build_market_features(scope, bars, now[0])
        old_feature = build_market_features(scope, old_bars, now[0])
        assert feature.model_dump_json() == old_feature.model_dump_json()
        window_hashes = []
        for minutes in (1440, 30):
            selected, old_selected = bars[-minutes:], old_bars[-minutes:]
            hashes = path_hashes(scope, selected)
            assert hashes == path_hashes(scope, old_selected)
            window_hashes.append(hashes)
            result = compute_path_risk(
                scope, bars, selected[0].open_at, bars[-1].close_at, as_of=now[0]
            )
            assert result.model_dump_json() == compute_path_risk(
                scope, old_bars, old_selected[0].open_at, old_bars[-1].close_at, as_of=now[0]
            ).model_dump_json()
        assert window_hashes[0] != window_hashes[1]
        query.store = old_store
        old_summary = query.summary(scope.scope_id).model_dump_json()
        query.store = service.store
        assert query.summary(scope.scope_id).model_dump_json() == old_summary
    assert counts["old"] >= 2880
    assert counts["new"] < counts["old"] // 100
    assert MarketOriginalParse.MAX_BYTES == 4 * 1024 * 1024
    request.node.user_properties.append(("urlsplit_counts", json.dumps(counts, sort_keys=True)))


def test_warm_parse_hints_cannot_hide_raw_tamper(runtime):
    database, service, _, now = runtime
    assert refresh(service) == 1
    assert len(load(service.store, SCOPE, now[0])) == 1440
    with database.session() as session:
        row = session.query(MarketCandleRecord).first()
        digest = row.capture_hash
    path = service.raw_archive.root / digest[:2] / digest
    original, stat = path.read_bytes(), path.stat()
    changed = original.replace(b'"100"', b'"101"', 1)
    assert changed != original and len(changed) == len(original)
    path.write_bytes(changed)
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    with pytest.raises(ValueError, match="archive_corrupt"):
        load(service.store, SCOPE, now[0])


def test_each_bar_boundary_and_fresh_capture_metadata_still_reject(runtime):
    database, service, _, now = runtime
    assert refresh(service) == 1
    bars = load(service.store, SCOPE, now[0])
    bar = bars[-1]
    with database.session() as session:
        capture = session.query(RawCaptureRecord).filter_by(body_ref=bar.capture_ref).one()
        identity, url, completed_at = capture.capture_id, capture.url, capture.completed_at
    # Cache lifetime is one verification only; a later changed row is re-read.
    for mutation in ("asset", "after_equal_open", "unaligned_after", "clock", "status", "error"):
        with database.session() as session:
            capture = session.get(RawCaptureRecord, identity)
            capture.url, capture.completed_at = url, completed_at
            capture.status_code, capture.error_code = 200, None
            if mutation == "asset":
                capture.url = url.replace("BTC-USDT", "ETH-USDT")
            elif mutation in {"after_equal_open", "unaligned_after"}:
                from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

                parts = urlsplit(url)
                query = parse_qs(parts.query)
                after = int(bar.open_at.timestamp() * 1000)
                query["after"] = [str(after if mutation == "after_equal_open" else after + 1)]
                capture.url = urlunsplit(parts._replace(query=urlencode(query, doseq=True)))
            elif mutation == "clock":
                capture.completed_at = NOW - timedelta(seconds=1)
            elif mutation == "status":
                capture.status_code = 503
            else:
                capture.error_code = "controlled_capture_failure"
        with pytest.raises(ValueError, match="capture_scope_or_clock_mismatch"):
            service.store._verify_originals(SCOPE, (bar,))
    with database.session() as session:
        capture = session.get(RawCaptureRecord, identity)
        capture.url, capture.completed_at = url, completed_at
        capture.status_code, capture.error_code = 200, None
    assert service.store._verify_originals(SCOPE, (bar,)) is None
    original_body = service.raw_archive.read(bar.capture_ref)
    for mutation in ("open_bar", "row_clock"):
        payload = json.loads(original_body)
        if mutation == "open_bar":
            payload["data"][bar.row_index][8] = "0"
        else:
            payload["data"][bar.row_index][0] = str(
                int(bar.open_at.timestamp() * 1000) - 60_000
            )
        body = json.dumps(payload).encode()
        digest, ref = service.raw_archive.put(body)
        with database.session() as session:
            capture = session.get(RawCaptureRecord, identity)
            capture.body_ref, capture.body_hash, capture.byte_count = ref, digest, len(body)
        # A fresh, hash-matching body still cannot substitute an open/other-minute row.
        altered = type(bar).model_validate(
            {**bar.model_dump(), "capture_ref": ref, "capture_hash": digest}
        )
        with pytest.raises(ValueError, match="market_store_row_(invalid|clock_mismatch)"):
            service.store._verify_originals(SCOPE, (altered,))
