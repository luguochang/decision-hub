"""Real SQLite lock boundary through the original Graph finalizer; no model."""

from __future__ import annotations

import asyncio
import importlib
import os
import sqlite3
from contextlib import contextmanager, nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

MAIN = Path(os.environ["DECISION_HUB_TEST_SOURCE_ROOT"]).resolve(strict=True)
CANDIDATE = MAIN


def load_candidate(name: str, relative: str) -> Any:
    module: Any = importlib.import_module(name)
    assert Path(module.__file__).resolve() == (MAIN / relative).resolve()
    return module


class CapturedGraph:
    def __init__(self, *_):
        self.nodes = {}

    def add_node(self, name, function, **_):
        self.nodes[name] = function

    def add_edge(self, *_):
        pass

    def add_conditional_edges(self, _, function, __):
        self.route = function

    def compile(self, **_):
        return self


class ProofStopped(Exception):
    pass


@pytest.mark.parametrize(
    "schema",
    [
        "research-perpetual-graph-round.v1",
        "research-graph-round-admission.v3",
    ],
)
def test_route_only_defers_exact_perpetual_locator(monkeypatch, schema):
    from packages.kernel.decision_hub_kernel.application import research_graph_binding as g

    graph = load_candidate(
        "packages.orchestration.langgraph.graphs.agentic_research_graph",
        "packages/orchestration/langgraph/graphs/agentic_research_graph.py",
    )
    monkeypatch.setattr(graph, "StateGraph", CapturedGraph)
    request = SimpleNamespace(run_id="run", output_schema_ref="decision.v2")
    monkeypatch.setattr(
        graph, "ResearchSessionRequest", SimpleNamespace(model_validate=lambda _: request)
    )
    monkeypatch.setattr(graph, "synthesis_protocol", lambda _: "decision_v2")
    monkeypatch.setattr(
        graph,
        "parse_graph_round_ref",
        lambda _: SimpleNamespace(
            row=SimpleNamespace(schema_version=schema),
        ),
    )

    @contextmanager
    def session():
        yield SimpleNamespace(
            connection=lambda: SimpleNamespace(
                connection=SimpleNamespace(driver_connection=SimpleNamespace(in_transaction=True)),
            )
        )

    def original_reader(*_, **__):
        raise ValueError("fixture_original_legacy_reader_reached")

    monkeypatch.setattr(g, "read_graph_round_in_session", original_reader)
    compiled = graph.build_agentic_research_graph(
        None,
        SimpleNamespace(
            database=SimpleNamespace(session=session),
        ),
    )
    state = {"request": {}, "graph_round_admission_ref": {"original": True}}
    if schema == "research-perpetual-graph-round.v1":
        assert compiled.route(state) == "finalize"
    else:
        with pytest.raises(ValueError, match="fixture_original_legacy_reader_reached"):
            compiled.route(state)


def test_cancellation_reaches_owned_proof_before_any_write(monkeypatch):
    import threading

    graph = load_candidate(
        "packages.orchestration.langgraph.graphs.agentic_research_graph",
        "packages/orchestration/langgraph/graphs/agentic_research_graph.py",
    )
    helper = load_candidate(
        "packages.kernel.decision_hub_kernel.application.perpetual_finalization",
        "packages/kernel/decision_hub_kernel/application/perpetual_finalization.py",
    )
    entered = threading.Event()
    aborted = threading.Event()
    writes = []

    def proof(*_, checkpoint=None):
        entered.set()
        for _ in range(200):
            if checkpoint is not None:
                try:
                    checkpoint()
                except Exception:
                    aborted.set()
                    raise
            if aborted.wait(0.001):
                break
        writes.append("would_write")
        raise ProofStopped

    request = SimpleNamespace(run_id="run", output_schema_ref="decision.v2")
    monkeypatch.setattr(graph, "StateGraph", CapturedGraph)
    monkeypatch.setattr(
        graph, "ResearchSessionRequest", SimpleNamespace(model_validate=lambda _: request)
    )
    monkeypatch.setattr(
        graph,
        "ResearchSessionResult",
        SimpleNamespace(model_validate=lambda _: SimpleNamespace(finished_at=None)),
    )
    monkeypatch.setattr(graph, "synthesis_protocol", lambda _: "decision_v2")
    monkeypatch.setattr(helper, "finalize_perpetual_graph", proof)
    compiled = graph.build_agentic_research_graph(None, SimpleNamespace(database=None))

    async def run():
        task = asyncio.create_task(
            compiled.nodes["finalize"](
                {
                    "request": {},
                    "latest_result": {},
                    "graph_round_admission_ref": {"original": True},
                }
            )
        )
        while not entered.is_set():
            await asyncio.sleep(0.001)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    assert aborted.is_set()
    assert writes == []


def test_expensive_proof_does_not_hold_reserved_writer(tmp_path, monkeypatch):
    from packages.kernel.decision_hub_kernel.application import research_graph_binding as g
    from packages.kernel.decision_hub_kernel.application import research_perpetual_graph as p

    graph = load_candidate(
        "packages.orchestration.langgraph.graphs.agentic_research_graph",
        "packages/orchestration/langgraph/graphs/agentic_research_graph.py",
    )
    helper_path = (
        CANDIDATE / "packages/kernel/decision_hub_kernel/application/perpetual_finalization.py"
    )
    if os.environ.get("FINALIZATION_BASELINE") != "1" and helper_path.exists():
        helper = load_candidate(
            "packages.kernel.decision_hub_kernel.application.perpetual_finalization",
            "packages/kernel/decision_hub_kernel/application/perpetual_finalization.py",
        )
        monkeypatch.setattr(helper, "callback_source_lease_scope", lambda *_: nullcontext(None))
    filename = tmp_path / "writer.sqlite3"
    with sqlite3.connect(filename) as connection:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("CREATE TABLE heartbeat (value INTEGER)")
        connection.execute("INSERT INTO heartbeat VALUES (0)")
    engine = create_engine("sqlite:///" + filename.as_posix())

    @contextmanager
    def session_scope():
        with Session(engine) as session:
            try:
                yield session
                session.commit()
            except BaseException:
                session.rollback()
                raise

    database = SimpleNamespace(session=session_scope, engine=engine)
    request = SimpleNamespace(run_id="run", output_schema_ref="decision.v2")
    latest = SimpleNamespace(finished_at=None)
    state = {
        "request": {"run_id": "run"},
        "latest_result": {},
        "graph_round_admission_ref": {"row": "original"},
    }
    observed = []

    def expensive(*_, **__):
        # This second physical connection models the real worker heartbeat.
        try:
            with sqlite3.connect(filename, timeout=0) as heartbeat:
                heartbeat.execute("UPDATE heartbeat SET value=value+1")
            observed.append("heartbeat_committed")
        except sqlite3.OperationalError as error:
            assert "locked" in str(error)
            observed.append("heartbeat_blocked")
        raise ProofStopped

    def prepare(session, *_):
        expensive(session)

    monkeypatch.setattr(graph, "StateGraph", CapturedGraph)
    monkeypatch.setattr(
        graph, "ResearchSessionRequest", SimpleNamespace(model_validate=lambda _: request)
    )
    monkeypatch.setattr(
        graph, "ResearchSessionResult", SimpleNamespace(model_validate=lambda _: latest)
    )
    monkeypatch.setattr(graph, "parse_graph_round_ref", lambda _: None)
    monkeypatch.setattr(graph, "prepare_graph_state_in_session", lambda *_: (True, state))
    monkeypatch.setattr(graph, "synthesis_protocol", lambda _: "decision_v2")
    monkeypatch.setattr(p, "read_round", expensive)
    monkeypatch.setattr(g, "_permission", lambda *_: None)
    monkeypatch.setattr(g, "prepare_graph_state_in_session", prepare)
    monkeypatch.setattr(
        graph, "freeze_graph_final_in_session", lambda session, **kw: p.freeze_final(session, **kw)
    )
    # Candidate preparation is still the real prepare_originals protocol;
    # its filesystem capture alone is replaced with this fixture's source.
    from packages.kernel.decision_hub_kernel.persistence import original_preparation as originals

    guard = SimpleNamespace(matches=lambda: True, root=MAIN)
    monkeypatch.setattr(g._ReadSourceGuard, "capture", lambda: guard)
    monkeypatch.setattr(originals._ConsumerSourceGuard, "capture", lambda *_: guard)
    try:
        compiled = graph.build_agentic_research_graph(None, SimpleNamespace(database=database))
        with pytest.raises(ProofStopped):
            asyncio.run(compiled.nodes["finalize"](state))
        assert observed == ["heartbeat_committed"]
    finally:
        engine.dispose()
