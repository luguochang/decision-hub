from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NoReturn

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from apps.hub_api.macro_liquidity_routes import macro_liquidity_router


def test_requires_owner_and_only_reads(tmp_path: Path) -> None:
    app = FastAPI()

    def owner(*args: Any) -> NoReturn:
        raise HTTPException(403, "owner_required")

    app.include_router(macro_liquidity_router(owner=owner, data_root=tmp_path))
    with TestClient(app) as client:
        assert client.get("/research/macro-liquidity").status_code == 403
        assert client.post("/research/macro-liquidity").status_code == 405
    assert list(tmp_path.iterdir()) == []


def test_missing_data_returns_unknown_without_writes(tmp_path: Path) -> None:
    app = FastAPI()
    app.include_router(macro_liquidity_router(owner=lambda *args: "owner", data_root=tmp_path,
                       now=lambda: datetime(2026, 10, 30, tzinfo=UTC)))
    with TestClient(app) as client:
        result = client.get("/research/macro-liquidity")
        assert result.status_code == 200
        assert result.headers["cache-control"] == "no-store"
        body = result.json()
        assert body["owner_id"] == "owner"
        assert len(body["metrics"]) == 10
        assert all(row["value"] is None for row in body["metrics"])
        assert len(body["gaps"]) == 11
        assert client.get("/research/macro-liquidity?as_of=2026-10-29").status_code == 422
    assert list(tmp_path.iterdir()) == []
