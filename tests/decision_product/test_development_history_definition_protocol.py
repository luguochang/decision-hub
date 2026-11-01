"""Protocol units with explicit namespace/auth spies, not historical data proof."""

import hashlib
import json
from contextlib import contextmanager
from datetime import timedelta
from types import ModuleType, SimpleNamespace

import pytest

from packages.kernel.decision_hub_kernel.application import development_history_reader as readers
from packages.kernel.decision_hub_kernel.application import research_graph_binding as binding
from tests.decision_product.development_history_test_support import AT, REFERENCE_JSON, RUN_ID


@pytest.fixture
def protocol(monkeypatch):
    events = []
    source = json.dumps({"graph_final_ref": json.loads(REFERENCE_JSON)})
    row = SimpleNamespace(
        output_id="source",
        payload_json=source,
        payload_hash=hashlib.sha256(source.encode()).hexdigest(),
        created_at=AT,
        run_id=RUN_ID,
        role="research_publication_source",
        schema_version="research-publication-source.v5",
    )
    session = SimpleNamespace(scalars=lambda stmt: [row], refresh=lambda value: None)
    original_reader = ModuleType("retained_original_reader")
    control = dict(result=[{"status": "original", "value": 0.123456789012345}, None], error=None)

    def render(reader, actual_session, **arguments):
        assert reader is original_reader and actual_session is session
        assert arguments == dict(
            owner_id="owner", run_id=RUN_ID, source=json.loads(source), known_at=AT
        )
        events.append("original_api_view")
        if control["error"] is not None:
            raise control["error"]
        return control["result"]

    monkeypatch.setattr(
        readers,
        "_definition_helpers",
        lambda: (
            lambda *args: ({"owner_id": "owner"}, {}),
            render,
        ),
    )
    reader = readers.DevelopmentHistoryReader.__new__(readers.DevelopmentHistoryReader)
    scope = SimpleNamespace(
        reader=reader, session=session, run_id=RUN_ID, reference_json=REFERENCE_JSON
    )

    def load(name):
        return binding if name.endswith("research_graph_binding") else original_reader

    @contextmanager
    def namespace(actual_scope):
        assert actual_scope is scope
        events.append("namespace_enter")
        try:
            yield load
        finally:
            events.append("namespace_exit")

    monkeypatch.setattr(readers, "_original_namespace", namespace)
    token = readers._ACTIVE.set(scope)
    try:
        yield SimpleNamespace(
            reader=reader, session=session, source=source, row=row, control=control, events=events
        )
    finally:
        readers._ACTIVE.reset(token)


def call(case, **changes):
    arguments = dict(
        run_id=RUN_ID,
        reference_json=REFERENCE_JSON,
        owner_id="owner",
        source_json=case.source,
        known_at=AT,
    )
    arguments.update(changes)
    return case.reader.read_definition_views(case.session, **arguments)


def test_definition_bridge_returns_detached_json_and_closes_namespace(protocol):
    probability, candidates = call(protocol)
    assert probability == protocol.control["result"][0] and candidates is None
    assert probability is not protocol.control["result"][0]
    assert probability["value"] == 0.123456789012345
    assert protocol.events == ["namespace_enter", "original_api_view", "namespace_exit"]


@pytest.mark.parametrize(
    "result",
    [
        [{"bad": float("nan")}, None],
        [{"bad": ModuleType("private")}, None],
        ["not_a_view", None],
        [{}, "not_a_view"],
        [{}, None, {}],
    ],
)
def test_non_json_or_wrong_view_shape_never_escapes(protocol, result):
    protocol.control["result"] = result
    with pytest.raises((ValueError, TypeError)):
        call(protocol)
    assert protocol.events[-1] == "namespace_exit"


def test_original_error_closes_namespace_without_replacement_cache(protocol):
    protocol.control["error"] = ValueError("original_proof_refused")
    with pytest.raises(ValueError, match="original_proof_refused"):
        call(protocol)
    assert protocol.events == ["namespace_enter", "original_api_view", "namespace_exit"]


def test_refresh_detects_source_row_changed_during_original_read(protocol):
    protocol.session.refresh = lambda row: setattr(row, "payload_hash", "changed")
    with pytest.raises(ValueError, match="read_boundary_changed"):
        call(protocol)
    assert protocol.events[-1] == "namespace_exit"


def test_wrong_source_schema_is_not_accepted_even_with_matching_body(protocol):
    protocol.row.schema_version = "foreign"
    with pytest.raises(ValueError, match="definition_source_mismatch"):
        call(protocol)
    assert "original_api_view" not in protocol.events


def test_source_identity_metadata_change_is_not_hidden_by_same_body(protocol):
    protocol.session.refresh = lambda row: setattr(row, "role", "foreign")
    with pytest.raises(ValueError, match="read_boundary_changed"):
        call(protocol)


@pytest.mark.parametrize(
    "change",
    [
        {"owner_id": "foreign"},
        {"source_json": "{}"},
        {"known_at": AT + timedelta(seconds=1)},
    ],
)
def test_owner_source_or_known_at_mismatch_cannot_render(protocol, change):
    with pytest.raises((ValueError, PermissionError)):
        call(protocol, **change)
    assert "original_api_view" not in protocol.events
    assert protocol.events[-1] == "namespace_exit"
