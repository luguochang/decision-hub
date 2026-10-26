"""Synthetic original proof, real issued readset/SQLite/permission fences."""

from __future__ import annotations

import hashlib
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from test_writer_boundary import MAIN, load_candidate

from packages.kernel.decision_hub_kernel.application import research_graph_binding as g
from packages.kernel.decision_hub_kernel.persistence import original_preparation as originals
from packages.kernel.decision_hub_kernel.persistence.db import (
    Database,
    DshSessionLinkRecord,
    RunRecord,
    RunRoleOutputRecord,
)

AT = datetime(2026, 10, 26, 12, tzinfo=UTC)


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    producer = load_candidate(
        "packages.kernel.decision_hub_kernel.application.research_perpetual_graph",
        "packages/kernel/decision_hub_kernel/application/research_perpetual_graph.py",
    )
    helper = load_candidate(
        "packages.kernel.decision_hub_kernel.application.perpetual_finalization",
        "packages/kernel/decision_hub_kernel/application/perpetual_finalization.py",
    )
    assert helper.p is producer
    database = Database("sqlite:///" + (tmp_path / "fences.sqlite3").as_posix())
    for model in (RunRecord, DshSessionLinkRecord, RunRoleOutputRecord):
        model.__table__.create(database.engine)
    with database.session() as session:
        session.add(
            RunRecord(
                run_id="run",
                event_id="event",
                status="running",
                created_at=AT,
                updated_at=AT,
                lease_owner="owner",
                lease_expires_at=AT + timedelta(seconds=200),
            )
        )
        session.add(
            DshSessionLinkRecord(
                run_id="run",
                dsh_session_id="session",
                request_hash="a" * 64,
                plugin_build_hash="b" * 64,
                state="completed",
                generation=1,
                upstream_identity_json="{}",
                deadline_at=AT + timedelta(seconds=100),
                created_at=AT,
                updated_at=AT,
            )
        )
        session.add(
            RunRoleOutputRecord(
                output_id="original",
                run_id="run",
                role="original",
                payload_json="{}",
                payload_hash=hashlib.sha256(b"{}").hexdigest(),
                schema_version="fixture.v1",
                created_at=AT,
            )
        )
    now = [AT]
    source_valid = [True]
    guard = SimpleNamespace(matches=lambda: source_valid[0], root=MAIN)
    monkeypatch.setattr(g._ReadSourceGuard, "capture", lambda: guard)
    monkeypatch.setattr(originals._ConsumerSourceGuard, "capture", lambda *_: guard)
    monkeypatch.setattr(helper, "callback_source_lease_scope", lambda *_: nullcontext(None))
    monkeypatch.setattr(g, "utcnow", lambda: now[0])
    monkeypatch.setattr(originals, "utcnow", lambda: now[0])
    result = SimpleNamespace(result="existing authenticated result")
    calls = []
    real_prepare = helper._prepare

    def authenticate(session, _state, owner):
        calls.append("authenticate")
        g._permission(session, "run", owner)
        link = session.get(DshSessionLinkRecord, "run")
        assert session.scalars(select(RunRoleOutputRecord)).all()
        boundary = originals.ExecutionBoundary(
            link.generation,
            link.dsh_session_id,
            link.request_hash,
            link.plugin_build_hash,
            link.deadline_at.replace(tzinfo=UTC),
        )
        return helper._Finalization(
            g.observation_json(_state["graph_round_admission_ref"]),
            "{}",
            "{}",
            boundary,
            result,
        )

    monkeypatch.setattr(helper, "_prepare", authenticate)
    state = {"request": {"run_id": "run"}, "graph_round_admission_ref": {}}
    value = SimpleNamespace(
        helper=helper,
        db=database,
        state=state,
        now=now,
        source_valid=source_valid,
        result=result,
        calls=calls,
        real_prepare=real_prepare,
    )
    try:
        yield value
    finally:
        database.engine.dispose()


def before_writer(fixture, monkeypatch, action):
    original = fixture.helper.begin_immediate

    def begin(session):
        action()
        original(session)

    monkeypatch.setattr(fixture.helper, "begin_immediate", begin)


def test_same_owner_heartbeat_renewal_is_not_changed_original(fixture, monkeypatch):
    def heartbeat():
        with fixture.db.session() as session:
            run = session.get(RunRecord, "run")
            run.lease_expires_at = AT + timedelta(seconds=90)
            run.updated_at = AT + timedelta(seconds=1)

    before_writer(fixture, monkeypatch, heartbeat)
    result = fixture.helper.finalize_perpetual_graph(fixture.db, fixture.state, "owner")
    assert result is fixture.result
    assert fixture.calls == ["authenticate"]


@pytest.mark.parametrize(
    "change,code",
    [
        ("owner", "readset_changed"),
        ("expiry", "writer_permission_lost"),
        ("cancel", "readset_changed"),
        ("generation", "readset_changed"),
        ("payload", "readset_changed"),
        ("phantom", "readset_changed"),
        ("source", "source_changed"),
        ("deadline", "deadline_elapsed"),
    ],
)
def test_fresh_writer_refuses_changed_inputs(fixture, monkeypatch, change, code):
    def changed():
        if change == "source":
            fixture.source_valid[0] = False
        elif change == "deadline":
            fixture.now[0] = AT + timedelta(seconds=100)
        else:
            with fixture.db.session() as session:
                if change in ("owner", "expiry", "cancel"):
                    run = session.get(RunRecord, "run")
                    if change == "owner":
                        run.lease_owner = "foreign"
                    elif change == "expiry":
                        run.lease_expires_at = AT
                    else:
                        run.status = "cancelled"
                elif change == "generation":
                    session.get(DshSessionLinkRecord, "run").generation = 2
                elif change == "payload":
                    session.get(RunRoleOutputRecord, "original").payload_json = '{"tamper":1}'
                else:
                    session.add(
                        RunRoleOutputRecord(
                            output_id="phantom",
                            run_id="run",
                            role="phantom",
                            payload_json="{}",
                            payload_hash="c" * 64,
                            schema_version="fixture.v1",
                            created_at=AT,
                        )
                    )

    before_writer(fixture, monkeypatch, changed)
    with pytest.raises((ValueError, PermissionError), match=code):
        fixture.helper.finalize_perpetual_graph(fixture.db, fixture.state, "owner")
    assert fixture.calls == ["authenticate"]


def test_abort_checkpoint_after_preparation_prevents_writer(fixture, monkeypatch):
    started = []
    original = fixture.helper.begin_immediate

    def begin(session):
        started.append(True)
        original(session)

    def checkpoint():
        if fixture.calls:
            raise RuntimeError("fixture_cancelled")

    monkeypatch.setattr(fixture.helper, "begin_immediate", begin)
    with pytest.raises(RuntimeError, match="fixture_cancelled"):
        fixture.helper.finalize_perpetual_graph(
            fixture.db,
            fixture.state,
            "owner",
            checkpoint=checkpoint,
        )
    assert started == []


def test_foreign_issued_carrier_is_rejected(fixture, monkeypatch):
    from dataclasses import replace

    original = fixture.helper.prepare_originals

    def forged(*args, **kwargs):
        return replace(original(*args, **kwargs))

    monkeypatch.setattr(fixture.helper, "prepare_originals", forged)
    with pytest.raises(ValueError, match="original_preparation_unissued"):
        fixture.helper.finalize_perpetual_graph(fixture.db, fixture.state, "owner")


def test_deadline_crossing_at_final_fence_rolls_back(fixture, monkeypatch):
    original = g._fence

    def fence(session, run_id, owner):
        fixture.now[0] = AT + timedelta(seconds=100)
        original(session, run_id, owner)

    monkeypatch.setattr(g, "_fence", fence)
    with pytest.raises(PermissionError, match="deadline_elapsed"):
        fixture.helper.finalize_perpetual_graph(fixture.db, fixture.state, "owner")


@pytest.mark.parametrize("kind", ["checkpoint", "legacy", "not_native"])
def test_checkpoint_tags_cannot_authorize_finalization(fixture, monkeypatch, kind):
    monkeypatch.setattr(fixture.helper, "_prepare", fixture.real_prepare)
    entered = []

    def check(_session, _state, _owner):
        if kind == "checkpoint":
            raise ValueError("research_graph_checkpoint_projection_changed")
        return kind != "not_native", fixture.state

    monkeypatch.setattr(g, "prepare_graph_state_in_session", check)
    monkeypatch.setattr(
        g,
        "parse_graph_round_ref",
        lambda _: SimpleNamespace(
            row=SimpleNamespace(schema_version="research-graph-round-admission.v3"),
        ),
    )
    monkeypatch.setattr(fixture.helper, "begin_immediate", lambda _: entered.append(True))
    code = "checkpoint_projection_changed" if kind == "checkpoint" else "protocol_mismatch"
    with pytest.raises(ValueError, match=code):
        fixture.helper.finalize_perpetual_graph(fixture.db, fixture.state, "owner")
    assert entered == []


def test_mutated_callers_locator_never_replaces_authenticated_locator(fixture, monkeypatch):
    fixture.state["graph_round_admission_ref"] = {"row": {"output_id": "authenticated"}}
    authenticated = fixture.helper._prepare
    produced = []

    def plan(session, state, owner):
        from dataclasses import replace

        return replace(authenticated(session, state, owner), existing=None)

    def produce(_session, **kwargs):
        produced.append(kwargs["frozen"].reference)
        return fixture.result

    before_writer(
        fixture,
        monkeypatch,
        lambda: fixture.state.update(
            graph_round_admission_ref={"row": {"output_id": "foreign"}},
        ),
    )
    monkeypatch.setattr(fixture.helper, "_prepare", plan)
    monkeypatch.setattr(g, "parse_graph_round_ref", lambda value: value)
    monkeypatch.setattr(g.ResearchPerpetualGraphRound, "model_validate_json", lambda _: None)
    monkeypatch.setattr(fixture.helper.p, "_freeze_authenticated_final", produce)
    assert (
        fixture.helper.finalize_perpetual_graph(
            fixture.db,
            fixture.state,
            "owner",
        )
        is fixture.result
    )
    assert produced == [{"row": {"output_id": "authenticated"}}]
