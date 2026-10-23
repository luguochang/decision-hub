"""真实临时库验证提交幂等、输入冻结与进程退出后的调度状态。"""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research.request_queue import RequestStatus, RequestStore, ResearchRequest

BTC = "BTC-USDT-PERP"
ETH = "ETH-USDT-PERP"


def test_submit_is_durable_idempotent_and_does_not_freeze_run(db_path: Path) -> None:
    now = datetime(2026, 1, 1, 20, tzinfo=timezone(timedelta(hours=8)))
    store = RequestStore(db_path, clock=lambda: now)
    request_id = str(uuid4())
    first, created = store.enqueue(request_id, BTC, "4h")
    assert created and first.status is RequestStatus.QUEUED
    assert first.created_at == now.astimezone(UTC)
    duplicate, created = RequestStore(db_path).enqueue(request_id, BTC, "4h")
    assert not created and duplicate == first
    assert store.get(request_id) == first
    with closing(sqlite3.connect(db_path)) as db:
        assert db.execute("SELECT count(*) FROM research_requests").fetchone() == (1,)
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'research_runs'").fetchone()
    with pytest.raises(CoreError) as caught:
        store.enqueue(request_id, ETH, "4h")
    assert caught.value.code is ErrorCode.STAGE_TRANSITION_INVALID
    assert caught.value.context["reason"] == "request_conflict"


def test_simultaneous_same_id_has_one_creation(db_path: Path) -> None:
    store, request_id = RequestStore(db_path), str(uuid4())

    def submit(_: int) -> tuple[ResearchRequest, bool]:
        return store.enqueue(request_id, BTC, "4h")

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(submit, range(6)))
    assert sum(created for _, created in results) == 1
    assert len({row.request_id for row, _ in results}) == 1


def test_claim_recovers_active_and_never_retries_settled_or_waiting(db_path: Path) -> None:
    store = RequestStore(db_path)
    first, second = str(uuid4()), str(uuid4())
    store.enqueue(first, BTC, "4h")
    store.enqueue(second, ETH, "4h")
    claimed = store.claim_next()
    assert claimed is not None and claimed.request_id == first
    recovered = RequestStore(db_path).claim_next()
    assert recovered is not None and recovered.request_id == first
    assert store.mark_waiting(first, "runtime_not_configured").status is RequestStatus.WAITING
    next_request = store.claim_next()
    assert next_request is not None and next_request.request_id == second
    settled = store.settle(
        second, error_code=ErrorCode.FEATURE_NOT_FOUND, error_reason="input_collection_failed"
    )
    assert settled.status is RequestStatus.SETTLED
    assert store.claim_next() is None
    retried = store.claim_next(include_waiting=True)
    assert retried is not None and retried.request_id == first
    store.settle(first)
    assert store.claim_next(include_waiting=True) is None


@pytest.mark.parametrize("symbol,horizon", [("SOL-USDT-PERP", "4h"), (BTC, "24h")])
def test_phase_two_inputs_are_restricted(db_path: Path, symbol: str, horizon: str) -> None:
    with pytest.raises(ValueError):
        RequestStore(db_path).enqueue(str(uuid4()), symbol, horizon)


def test_invalid_uuid_and_naive_clock_rejected(db_path: Path) -> None:
    with pytest.raises(ValueError):
        RequestStore(db_path).enqueue("not-a-uuid", BTC, "4h")
    with pytest.raises(ValueError):
        RequestStore(db_path, clock=lambda: datetime(2026, 1, 1)).enqueue(str(uuid4()), BTC, "4h")


def test_queue_inputs_cannot_be_replaced_or_mutated(db_path: Path) -> None:
    store, request_id = RequestStore(db_path), str(uuid4())
    first, _ = store.enqueue(request_id, BTC, "4h")
    with closing(sqlite3.connect(db_path)) as db:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "UPDATE research_requests SET symbol = ? WHERE request_id = ?", (ETH, request_id)
            )
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("INSERT OR REPLACE INTO research_requests SELECT * FROM research_requests")
    assert store.get(request_id) == first


def test_migration_creates_queue_without_runtime_schema_creation(tmp_path: Path) -> None:
    path = tmp_path / "migrated.sqlite3"
    config = Config("migrations_v3/alembic.ini")
    config.set_main_option("sqlalchemy.url", f"sqlite:///{path.as_posix()}")
    command.upgrade(config, "v3_research_requests_007")
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "v3_research_requests_007",
        )
        assert db.execute("SELECT count(*) FROM research_requests").fetchone() == (0,)
