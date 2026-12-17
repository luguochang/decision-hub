"""Pending K05 controls; no test/SQL/HTTP execution in the preparation turn.

The injected owner resolver is a declared test seam, not a delivered owner login.
Private originals are made by the actual submission/fact/capture producers.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from apps.hub_api.evidence_input_routes import evidence_input_router
from packages.contracts_py.decision_hub_contracts import FactEnvelope, ObservationCreate
from packages.kernel.decision_hub_kernel.application.analyze import AnalyzeTextService
from packages.kernel.decision_hub_kernel.application.fact_lineage import FactLineageStore
from packages.kernel.decision_hub_kernel.application.fact_store import (
    ResearchFactStore,
    research_fact_instance_id,
    research_fact_payload_hash,
)
from packages.kernel.decision_hub_kernel.application.research_evidence import (
    research_evidence_content_hash,
    research_evidence_instance_id,
)
from packages.kernel.decision_hub_kernel.application.research_submission import (
    submit_research_observation,
)
from packages.kernel.decision_hub_kernel.application.research_task import ResearchTaskService
from packages.kernel.decision_hub_kernel.persistence.db import (
    Database,
    FactVersionRecord,
    ResearchEvidenceRecord,
    utcnow,
)
from packages.provider_adapters.research.raw_capture import CaptureBatch, RawBodyArchive
from packages.workbench_adapters.evidence_inputs import EvidenceInputQuery
from tests.dsh_native.test_dsh_web_runtime import _request


def test_missing_trusted_owner_resolver_never_uses_header_or_reads_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    def forbidden(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("missing owner authority entered original reader")

    monkeypatch.setattr(EvidenceInputQuery, "read", forbidden)
    app = FastAPI()
    # No constructor DB operations: router only stores the query reference.
    app.include_router(evidence_input_router(Database.__new__(Database), tmp_path))
    with TestClient(app) as client:
        response = client.get(
            "/v1/research/runs/run-not-admitted/evidence/ev-not-admitted/input",
            headers={"X-Owner-Id": "owner"},
        )
        assert response.status_code == 403
        assert response.json()["detail"] == "research_evidence_input_owner_authority_unavailable"


def test_private_real_fact_and_raw_originals_are_read_only_and_tamper_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    class NoExecution:
        async def execute(self, *_args: Any, **_kwargs: Any) -> Any:
            raise AssertionError("saved-input control attempted model execution")

    data = tmp_path / "data"
    monkeypatch.setenv("DECISION_HUB_DATA_DIR", str(data))
    database = Database(f"sqlite+pysqlite:///{tmp_path / 'private30.sqlite3'}")
    database.create_all()
    try:
        analyzer = AnalyzeTextService(database, NoExecution())
        queued = submit_research_observation(
            analyzer, ObservationCreate.model_validate({
                "text": "当前 BTC 价格和成交量", "source_id": "decision-desk-latest-advice",
                "source_type": "manual", "language": "zh", "event_hint": "crypto_market_snapshot",
            }), "k05:original-owner-request", owner_id="private-owner",
        )
        now = utcnow()
        ResearchTaskService(database, clock=lambda: now).freeze(
            _request(queued.run_id).model_copy(update={
                "event_id": queued.event_id, "pit_cutoff_at": now,
            }),
        )
        raw = b'{"code":"0","data":[{"last":"78000","vol24h":"24"}]}'
        lineage = FactLineageStore(database)
        batch = CaptureBatch("private-k05-call", "k05-control.v1", RawBodyArchive(data / "raw-captures"),
                             lineage.record_capture)
        batch.record(url="https://www.okx.com/api/v5/market/ticker?instId=BTC-USDT",
                     started_at=now, completed_at=now, response=httpx.Response(200, content=raw))
        excerpt = '{"field":"price","instrument":"BTC-USDT","value":"78000"}'
        content_hash = research_evidence_content_hash(
            requirement_id="crypto_spot_confirmation", kind="market", authority="exchange",
            source_id="okx-public", source_url="https://www.okx.com/api/v5/market/ticker",
            published_at=None, excerpt=excerpt, structured_payload_ref=None,
        )
        evidence_id = research_evidence_instance_id(content_hash=content_hash,
                                                    research_session_id="private-k05-session")
        with database.session() as session:
            session.add(ResearchEvidenceRecord(
                evidence_id=evidence_id, run_id=queued.run_id, capability_id="market.crypto_spot",
                requirement_id="crypto_spot_confirmation", kind="market", authority="exchange",
                source_id="okx-public", source_url="https://www.okx.com/api/v5/market/ticker",
                published_at=None, observed_at=now, received_at=now, content_hash=content_hash,
                excerpt=excerpt, research_session_id="private-k05-session", round=1,
                quality="accepted", freshness_status="fresh", accepted_at=now,
            ))
            session.flush()
            lineage.bind_parsed(session, evidence_ids=[evidence_id], captures=batch.captures,
                                parser_version="k05-control.v1")
        semantic: dict[str, Any] = {
            "requirement_id": "crypto_spot_confirmation", "metric_family": "crypto.spot",
            "field": "price", "instrument": "BTC-USDT", "venue": "okx", "value": "78000",
            "unit": "USDT", "window_start_at": None, "window_end_at": None, "event_offset": None,
            "published_at": None, "source_id": "okx-public", "independence_group": "okx",
            "delay_class": "realtime", "payload_schema_ref": "okx.public-market.v1",
            "attributes": {},
        }
        payload_hash = research_fact_payload_hash(**semantic)
        fact = FactEnvelope.model_validate({
            "schema_version": "fact-envelope.v1", **semantic,
            "fact_id": research_fact_instance_id(evidence_id=evidence_id, payload_hash=payload_hash),
            "evidence_id": evidence_id, "observed_at": now, "received_at": now,
            "quality": "candidate", "payload_hash": payload_hash,
        })
        ResearchFactStore(database).accept_facts(
            run_id=queued.run_id, capability_id="market.crypto_spot", facts=[fact], cutoff_at=utcnow(),
        )
        app = FastAPI()
        app.include_router(evidence_input_router(database, data, owner_resolver=lambda _request: "private-owner"))
        url = f"/v1/research/runs/{queued.run_id}/evidence/{evidence_id}/input"
        with TestClient(app) as client:
            first = client.get(url)
            assert first.status_code == 200, first.text
            value = first.json()
            assert value["status"] == "verified" and not value["financial_qualified"]
            assert not value["historical_pit_verified"]
            assert first.headers["cache-control"] == "private, no-store"
            assert first.headers["x-content-type-options"] == "nosniff"
            by_kind = {item["kind"]: item for item in value["bodies"]}
            original = by_kind["http_response"]
            assert base64.b64decode(original["body_base64"]) == raw
            assert original["body_sha256"] == hashlib.sha256(raw).hexdigest()
            assert original["byte_count"] == len(raw)
            normalized = by_kind["normalized_fact_version"]
            body = base64.b64decode(normalized["body_base64"])
            assert normalized["body_sha256"] == hashlib.sha256(body).hexdigest()
            assert json.loads(body)["value"] == "78000"
            assert normalized["adoption"]["fact_id"] == fact.fact_id
            assert client.get(url).json() == value
            app.state.research_evidence_input_owner_resolver = lambda _request: "wrong-owner"
            wrong_app = FastAPI()
            wrong_app.include_router(evidence_input_router(database, data, owner_resolver=lambda _request: "wrong-owner"))
            with TestClient(wrong_app) as wrong_client:
                assert wrong_client.get(url).status_code == 403
            assert client.get(url.replace(queued.run_id, "wrong-run")).status_code in {403, 404}
            capture_hash = original["body_sha256"]
            path = data / "raw-captures" / capture_hash[:2] / capture_hash
            stamp = path.stat()
            path.write_bytes(b"x" * len(raw))
            os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            assert client.get(url).status_code == 409
            path.write_bytes(raw)
            with database.session() as session:
                version = session.scalar(select(FactVersionRecord))
                saved = version.payload_json
                changed = json.loads(saved)
                changed["value"] = "99999"
                version.payload_json = json.dumps(changed)
            assert client.get(url).status_code == 409
            with database.session() as session:
                session.scalar(select(FactVersionRecord)).payload_json = saved
            assert client.get(url).json() == value
        # GET left no query_only setting behind in the pool. Test setup writes
        # are declared; the reader itself provides physical query_only + rollback.
        with database.engine.connect() as connection:
            assert connection.exec_driver_sql("PRAGMA query_only").scalar_one() == 0
    finally:
        database.engine.dispose()
