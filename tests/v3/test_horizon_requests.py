"""24h 入口与真实队列表迁移；72h 仍由后续实际验收开放。"""

import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from apps.api_v3.main import create_app
from packages.core_v3.research.request_queue import RequestStore


def test_public_24h_submission_is_idempotent_and_not_interchangeable_with_4h(db_path: Path) -> None:
    body = {"request_id": str(uuid4()), "symbol": "BTC-USDT-PERP", "horizon": "24h"}
    with TestClient(create_app(db_path=db_path)) as client:
        first = client.post("/api/v3/research", json=body)
        assert first.status_code == 202 and first.json()["horizon"] == "24h"
        assert client.post("/api/v3/research", json=body).status_code == 200
        assert client.post("/api/v3/research", json={**body, "horizon": "4h"}).status_code == 409
        assert client.get(f"/api/v3/research/{body['request_id']}").json()["horizon"] == "24h"
        assert client.post("/api/v3/research", json={**body, "horizon": "72h"}).status_code == 422
    with pytest.raises(ValueError):
        RequestStore(db_path).enqueue(str(uuid4()), body["symbol"], "72h")


def test_migration_preserves_existing_rows_and_immutable_guards(tmp_path: Path) -> None:
    path = tmp_path / "old.sqlite3"
    root = Path(__file__).resolve().parents[2]
    config = Config(str(root / "migrations_v3" / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{path.as_posix()}")
    command.upgrade(config, "v3_reports_008")
    request_id = str(uuid4())
    old = (
        request_id,
        "ETH-USDT-PERP",
        "4h",
        "waiting",
        "2026-01-01T00:00:00Z",
        "2026-01-02T00:00:00Z",
        "feature_not_found",
        "actual-failure",
    )
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("INSERT INTO research_requests VALUES (?,?,?,?,?,?,?,?)", old)
    command.upgrade(config, "head")
    with closing(sqlite3.connect(path)) as db, db:
        assert db.execute("SELECT * FROM research_requests").fetchall() == [old]
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "v3_horizon_requests_009",
        )
        for statement in (
            "UPDATE research_requests SET horizon='24h'",
            "DELETE FROM research_requests",
            "INSERT OR REPLACE INTO research_requests SELECT * FROM research_requests",
        ):
            with pytest.raises(sqlite3.IntegrityError, match="stage_transition_invalid"):
                db.execute(statement)
        assert db.execute("SELECT * FROM research_requests").fetchall() == [old]
        private = (str(uuid4()), *old[1:2], "72h", *old[3:])
        db.execute("INSERT INTO research_requests VALUES (?,?,?,?,?,?,?,?)", private)
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO research_requests VALUES (?,?,?,?,?,?,?,?)",
                (str(uuid4()), *old[1:2], "48h", *old[3:]),
            )
    created, fresh = RequestStore(path).enqueue(str(uuid4()), "BTC-USDT-PERP", "24h")
    assert fresh and created.horizon == "24h"
