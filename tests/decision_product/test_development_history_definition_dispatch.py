"""Production Query control flow only; spies never certify report material."""

from contextlib import contextmanager
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from packages.kernel.decision_hub_kernel.application import commit
from packages.kernel.decision_hub_kernel.application import perpetual_saved_action as actions
from packages.kernel.decision_hub_kernel.application import perpetual_saved_report as reports
from packages.kernel.decision_hub_kernel.persistence.db import (
    ResearchResultRecord,
    RunRecord,
)

AT = datetime(2026, 11, 1, 10, tzinfo=UTC)
SOURCE = (
    '{"perpetual_binding":{},"candidate":{"perpetual_synthesis":'
    '{"synthesis":{},"review_request":{}}},"graph_final_ref":{}}'
)


class StopAfterDefinitions(Exception):
    pass


class MainSelectorReached(Exception):
    pass


class HistoricalSpy:
    def __init__(self, events, *, fail=False):
        self.events, self.active, self.fail = events, False, fail

    @contextmanager
    def publication_scope(self, session, run_id, reference):
        assert run_id == "run" and reference == "reference"
        self.active = True
        self.events.append("scope_enter")
        try:
            yield
        finally:
            self.active = False
            self.events.append("scope_exit")

    def read_definition_views(self, session, **arguments):
        assert self.active
        assert arguments == dict(
            run_id="run",
            reference_json="reference",
            owner_id="owner",
            source_json=SOURCE,
            known_at=AT,
        )
        self.events.append("historical_definitions")
        if self.fail:
            raise ValueError("original_definition_failure")
        return {"from": "original_reader"}, None


@pytest.fixture
def query_case(monkeypatch):
    events = []
    source = SimpleNamespace(
        payload_json=SOURCE,
        payload_hash="source",
        output_id="source",
        schema_version=reports.SOURCE_SCHEMA,
        created_at=AT,
        role=reports.SOURCE_ROLE,
    )
    run = SimpleNamespace(artifact_id="artifact", finished_at=AT, event_id="event")
    session = SimpleNamespace(
        connection=lambda: SimpleNamespace(exec_driver_sql=lambda sql: None),
        scalar=lambda stmt: source,
        get=lambda kind, key, **kw: (
            run
            if kind is RunRecord
            else (SimpleNamespace(payload_json="{}") if kind is ResearchResultRecord else {})
        ),
    )

    @contextmanager
    def context():
        yield session

    database = SimpleNamespace(session=context)
    monkeypatch.setattr(
        reports,
        "read_perpetual_admission_identity_in_session",
        lambda *args: ({"owner_id": "owner"}, {}),
    )
    monkeypatch.setattr(
        reports, "ResearchSessionResult", SimpleNamespace(model_validate_json=lambda v: {})
    )
    ref = SimpleNamespace(row=SimpleNamespace(recorded_at=AT), model_dump_json=lambda: "reference")
    monkeypatch.setattr(reports, "parse_graph_final_ref", lambda body: ref)
    monkeypatch.setattr(
        commit, "_read_publication_source_in_session", lambda *args, **kw: ("artifact", None)
    )
    monkeypatch.setattr(commit, "_artifact_body", lambda value: {})

    def main_definitions(*args, **kw):
        events.append("main_definitions")
        raise MainSelectorReached

    monkeypatch.setattr(reports, "_report_definition_views", main_definitions)

    def action(*args, **kw):
        events.append("action")
        raise StopAfterDefinitions

    monkeypatch.setattr(actions, "read_saved_perpetual_action_in_session", action)
    return database, events, session


def test_query_uses_historical_definitions_inside_scope_and_action_outside(query_case):
    database, events, _ = query_case
    reader = HistoricalSpy(events)
    query = reports.PerpetualSavedReportQuery(database, now=lambda: AT, historical_reader=reader)
    with pytest.raises(StopAfterDefinitions):
        query.read("owner", "run")
    assert events == ["scope_enter", "historical_definitions", "scope_exit", "action"]
    assert not reader.active


def test_original_definition_failure_propagates_without_main_or_action(query_case):
    database, events, _ = query_case
    reader = HistoricalSpy(events, fail=True)
    query = reports.PerpetualSavedReportQuery(database, now=lambda: AT, historical_reader=reader)
    with pytest.raises(ValueError, match="original_definition_failure"):
        query.read("owner", "run")
    assert events == ["scope_enter", "historical_definitions", "scope_exit"]


def test_non_development_path_keeps_current_reader(query_case):
    database, events, _ = query_case
    with pytest.raises(MainSelectorReached):
        reports.PerpetualSavedReportQuery(database, now=lambda: AT).read("owner", "run")
    assert events == ["main_definitions"]


def test_owner_rejection_precedes_history_scope_and_definition_reader(query_case):
    database, events, _ = query_case
    reader = HistoricalSpy(events)
    with pytest.raises(PermissionError, match="owner_mismatch"):
        reports.PerpetualSavedReportQuery(database, now=lambda: AT, historical_reader=reader).read(
            "foreign",
            "run",
        )
    assert events == []
