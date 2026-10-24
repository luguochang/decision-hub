"""Explicit source stub and session adapters; not full authorization fixtures."""

from typing import Any

import pytest
from tests.decision_product.test_okx_perpetual_original import NOW
from tests.decision_product.test_perpetual_paper import book, service


@pytest.fixture(autouse=True)
def source_boundary(monkeypatch: pytest.MonkeyPatch) -> None:
    # Actual D candidates/SQL readsets, without filesystem admission claims.
    from packages.kernel.decision_hub_kernel.application import research_graph_binding
    from packages.kernel.decision_hub_kernel.persistence import original_preparation

    class Source:
        root = None

        def matches(self) -> bool:
            return True

    source = Source()
    monkeypatch.setattr(research_graph_binding._ReadSourceGuard, "capture", lambda: source)
    monkeypatch.setattr(original_preparation._ConsumerSourceGuard, "capture", lambda *args: source)


def read_book(runtime: Any, reader: Any) -> Any:
    return reader(instrument_ref=runtime[3], capture_id="book", cutoff=NOW)


def _selection_inputs(runtime: Any) -> tuple[Any, list[dict[str, Any]]]:
    from datetime import timedelta

    from sqlalchemy import text

    at = NOW + timedelta(seconds=2)
    for name, when in (("early", NOW), ("eligible", at), ("tail", at)):
        book(runtime, capture_id=name, at=when)
    with runtime[0].session() as session:
        session.execute(text("CREATE TABLE bundle_inputs (kind TEXT PRIMARY KEY, value TEXT)"))
        for kind in ("owner", "run", "settings", "account", "range"):
            session.execute(
                text("INSERT INTO bundle_inputs VALUES (:kind, 'original')"), {"kind": kind}
            )

    rows = [
        dict(
            body=dict(event="captured", capture_ids=[name, "unused"], recorded_at=at.isoformat()),
            ref=name,
            cutoff=at,
        )
        for name in ("early", "eligible", "tail")
    ]
    return at, rows


@pytest.fixture
def selection_case(runtime: Any) -> Any:
    from datetime import timedelta
    from types import SimpleNamespace

    from sqlalchemy import text

    from packages.kernel.decision_hub_kernel.application.perpetual_manual_execution import (
        PerpetualManualPaperService,
    )

    at, rows = _selection_inputs(runtime)

    def read(session: Any, kinds: tuple[str, ...]) -> None:
        for kind in kinds:
            session.execute(
                text("SELECT value FROM bundle_inputs WHERE kind=:kind"), {"kind": kind}
            ).all()

    calls: list[str] = []
    intent = SimpleNamespace(
        phase="entry", owner_id="owner", eligible_at=NOW, quote_deadline=NOW + timedelta(seconds=5)
    )
    svc = object.__new__(PerpetualManualPaperService)
    svc.database, svc.paper = runtime[0], service(runtime)
    svc.clock = lambda: at

    def entry(
        owner: str, command: Any, *, accepted_intent: Any, session: Any, at: Any = None
    ) -> dict[str, Any]:
        calls.append("entry")
        read(session, ("owner", "run", "settings"))
        return {"latest_entry_at": intent.quote_deadline.isoformat()}

    def account(session: Any, current: Any) -> dict[str, Any]:
        calls.append("account")
        read(session, ("account",))
        return {
            "ledger": {
                "instrument_refs": {"okx:BTC-USDT-SWAP": runtime[3].model_dump(mode="json")}
            },
            "episode": None,
        }

    def observations(current: Any, *, session: Any) -> list[Any]:
        calls.append("observations")
        session.execute(text("SELECT value FROM bundle_inputs WHERE kind LIKE 'range%'")).all()
        return rows

    svc._prepare, svc._account_in_session, svc._observations = entry, account, observations
    # Only the clock bracket is omitted here; read_book still uses the real raw decoder.
    rows[0]["body"]["capture_ids"][1] = None
    rows[1]["body"]["capture_ids"][1] = None
    rows[2]["body"]["capture_ids"] = ["missing-tail", None]
    command = SimpleNamespace(partition=SimpleNamespace(instrument_id="okx:BTC-USDT-SWAP"))
    return SimpleNamespace(
        service=svc, intent=intent, command=command, now=at, calls=calls, rows=rows
    )


@pytest.fixture
def actual_payload(runtime: Any) -> dict[str, Any]:
    from datetime import timedelta
    from decimal import Decimal

    from packages.kernel.decision_hub_kernel.application.perpetual_execution_protocol import (
        PerpetualPaperProtocolService,
    )
    from packages.kernel.decision_hub_kernel.persistence.perpetual_execution_adapter import (
        PerpetualExecutionAdapter,
    )
    from packages.kernel.decision_hub_kernel.persistence.perpetual_paper_repository import (
        PerpetualPaperRepository,
    )
    from tests.decision_product.test_perpetual_paper import creation

    svc = service(runtime)
    svc.create_account("owner", creation(runtime))
    protocol = PerpetualPaperProtocolService(
        runtime[0], runtime[2], clock=lambda: NOW
    ).register_manual(
        owner_id="owner",
        account_id="practice",
        trial_id="bundle-types",
        start_at=NOW,
        end_at=NOW + timedelta(hours=1),
    )
    with runtime[0].session() as session:
        ledger = PerpetualPaperRepository(session).current("owner", "practice")
        episode = PerpetualExecutionAdapter(session).episode(ledger["account_key"])
    payload = dict(
        entry_auth=dict(protocol=protocol.model_dump(mode="json")),
        account_auth=dict(ledger=ledger, episode=episode),
        observations=[dict(cutoff=NOW)],
        decimal=Decimal("1.00"),
        held_episode=({"remaining_contracts": "0.01"}, {"ref": "unit", "hash": "a" * 64}),
    )
    return payload


def prepare_selection(case: Any) -> Any:
    from packages.kernel.decision_hub_kernel.application.perpetual_manual_preparation import (
        prepare_manual_execution,
    )

    return prepare_manual_execution(case.service, case.intent, case.command, case.now)
