"""Synthetic manual edges + private Windows files/SQLite; no Main admission claim."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import event, text

from packages.kernel.decision_hub_kernel.application import perpetual_manual_execution as manual
from packages.kernel.decision_hub_kernel.application import perpetual_paper as paper
from packages.kernel.decision_hub_kernel.persistence.callback_source_lease import (
    CallbackSourceLease,
)
from packages.kernel.decision_hub_kernel.persistence.db import Database

AT = datetime(2026, 10, 24, 6, 0, tzinfo=UTC)


def _nothing(*args: Any, **kwargs: Any) -> None:
    return None


def _fields(*args: Any, **kwargs: Any) -> dict[str, Any]:
    return {}


def _false(*args: Any, **kwargs: Any) -> bool:
    return False


def fixture_operation(*args: Any) -> tuple[dict[str, Any], None]:
    return {"value": "original"}, None


class _PrivateGraph:
    def __init__(self, root: Path, source: Path) -> None:
        self.root = root
        self.files = (
            (source.relative_to(root).as_posix(), hashlib.sha256(source.read_bytes()).hexdigest()),
        )

    def matches_identity(self) -> bool:
        return tuple(p.relative_to(self.root).as_posix() for p in self.root.rglob("*.py")) == tuple(
            path for path, _ in self.files
        )

    def matches(self) -> bool:
        return self.matches_identity() and all(
            hashlib.sha256((self.root / path).read_bytes()).hexdigest() == digest
            for path, digest in self.files
        )


def _locked(source: Path) -> None:
    for operation in (
        lambda: source.write_bytes(b"must be refused"),
        source.unlink,
        lambda: source.parent.rename(source.parent.with_name("must-not-rename")),
    ):
        with pytest.raises(PermissionError):
            operation()


@pytest.fixture
def private_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    root = (tmp_path / "source").resolve()
    for folder in ("application", "decision", "persistence"):
        (root / "packages/kernel/decision_hub_kernel" / folder).mkdir(parents=True)
    source = root / "packages/kernel/decision_hub_kernel/application/guarded.py"
    source.write_bytes(b"# private synthetic source\n")

    # Real consumer capture, real native HANDLEs; only the Graph admission is private/synthetic.
    def capture() -> _PrivateGraph:
        return _PrivateGraph(root, source)

    monkeypatch.setattr(
        "packages.kernel.decision_hub_kernel.application.research_graph_binding."
        "_ReadSourceGuard.capture",
        capture,
    )
    leases: list[CallbackSourceLease] = []
    original = CallbackSourceLease.__init__

    def remember(self: CallbackSourceLease, *args: Any, **kwargs: Any) -> None:
        original(self, *args, **kwargs)
        leases.append(self)

    monkeypatch.setattr(CallbackSourceLease, "__init__", remember)
    return SimpleNamespace(source=source, leases=leases)


def _adapter_type(state: Any) -> type:
    class Adapter:
        def __init__(self, session: Any) -> None:
            self.session = session

        def intent(self, identifier: str) -> Any:
            assert identifier == state.intent.id
            return state.intent

        def result(self, intent: Any) -> Any:
            value = self.session.execute(
                text("SELECT body FROM q033_results WHERE id=:id"), {"id": intent.id}
            ).scalar_one_or_none()
            return json.loads(value) if value is not None else None

        def append_result(self, intent: Any, result: Any, now: Any) -> None:
            self.session.info["q033_writer"] = True
            state.native = self.session.connection().connection.driver_connection
            _locked(state.source)
            self.session.execute(
                text("INSERT INTO q033_results VALUES (:id, :body)"),
                {"id": intent.id, "body": json.dumps(result)},
            )
            if state.mode == "rollback":
                raise state.failure

    return Adapter


def _service(database: Database, state: Any) -> Any:
    svc: Any = object.__new__(manual.PerpetualManualPaperService)
    svc.database = database
    svc.paper = object.__new__(paper.PerpetualPaperService)
    svc.paper.database = database
    svc.clock = lambda: AT
    svc._authority = _nothing
    svc._terminal_entry = _nothing

    def entry(*args: Any, session: Any, at: Any, **kwargs: Any) -> Any:
        state.entry_times.append(at)
        session.execute(text("SELECT value FROM q033_inputs")).all()
        return {"latest_entry_at": (AT + timedelta(hours=1)).isoformat()}

    svc._prepare = entry

    def account(*args: Any) -> dict[str, Any]:
        return {"ledger": {}, "episode": None}

    def observations(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        return []

    svc._account_in_session, svc._observations = account, observations
    return svc


@pytest.fixture
def manual_case(tmp_path: Path, private_source: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    database = Database(f"sqlite+pysqlite:///{tmp_path / 'manual.sqlite3'}")
    with database.session() as session:
        session.execute(text("CREATE TABLE q033_inputs (value TEXT)"))
        session.execute(text("INSERT INTO q033_inputs VALUES ('original')"))
        session.execute(text("CREATE TABLE q033_results (id TEXT PRIMARY KEY, body TEXT)"))
    state = SimpleNamespace(
        database=database,
        source=private_source.source,
        leases=private_source.leases,
        mode="commit",
        native=None,
        commits=0,
        rollbacks=0,
        parents=[],
        entry_times=[],
        failure=RuntimeError("private_manual_cancelled"),
        intent=SimpleNamespace(
            id="lease-intent",
            phase="entry",
            owner_id="owner",
            plan_id="plan",
            eligible_at=AT - timedelta(seconds=2),
            quote_deadline=AT - timedelta(seconds=1),
            command_json="synthetic",
            revision=SimpleNamespace(model_dump=_fields),
        ),
        command=SimpleNamespace(partition=SimpleNamespace(instrument_id="okx:BTC-USDT-SWAP")),
    )
    state.service = _service(database, state)
    monkeypatch.setattr(manual, "PerpetualExecutionAdapter", _adapter_type(state))

    def command(value: str) -> Any:
        return state.command

    monkeypatch.setattr(manual, "parse_manual_execution", command)
    monkeypatch.setattr(manual, "condition_new_exposure_blocked_in_session", _false)
    original = paper.prepare_originals

    def prepare(*args: Any, **kwargs: Any) -> Any:
        parent = original(*args, **kwargs)
        state.parents.append(parent)
        return parent

    monkeypatch.setattr(paper, "prepare_originals", prepare)
    _commit_observers(database, state)
    try:
        yield state
    finally:
        database.engine.dispose()


def _commit_observers(database: Database, state: Any) -> None:
    def committed(session: Any) -> None:
        if session.info.get("q033_writer"):
            assert not state.native.in_transaction
            _locked(state.source)
            state.commits += 1
            if state.mode == "ack_unknown":
                raise OSError("private_commit_ack_unknown")

    def rolled_back(session: Any) -> None:
        if session.info.get("q033_writer"):
            _locked(state.source)
            state.rollbacks += 1

    event.listen(database.factory.class_, "after_commit", committed)
    event.listen(database.factory.class_, "after_rollback", rolled_back)


def result_count(state: Any) -> int:
    with state.database.session() as session:
        return session.execute(text("SELECT COUNT(*) FROM q033_results")).scalar_one()


def assert_released(state: Any) -> None:
    assert state.leases and all(not lease.active for lease in state.leases)
    assert all(not lease._files and not lease._directories for lease in state.leases)
    state.source.write_bytes(b"# released\n")
