"""Actual DEV read scopes; absent proof never becomes a definition cache."""

import pytest

from packages.kernel.decision_hub_kernel.application import development_history_reader as readers
from tests.decision_product.development_history_test_support import (
    AT,
    REFERENCE_JSON,
    RUN_ID,
    HistoryCase,
)
from tests.decision_product.development_history_test_support import (
    history_case as history_case,
)


def invoke(reader, session, **changes):
    method = getattr(reader, "read_definition_views", None)
    assert callable(method), "bounded original definitions bridge is absent"
    arguments = dict(
        run_id=RUN_ID,
        reference_json=REFERENCE_JSON,
        owner_id="owner",
        source_json="{}",
        known_at=AT,
    )
    arguments.update(changes)
    return method(session, **arguments)


def test_definition_bridge_requires_active_scope(history_case: HistoryCase) -> None:
    reader = readers.DevelopmentHistoryReader(history_case.database, history_case.snapshot)
    with history_case.session() as session:
        with pytest.raises(ValueError, match="development_history_scope_mismatch"):
            invoke(reader, session)


@pytest.mark.parametrize("change", [{"run_id": "foreign"}, {"reference_json": "{}"}])
def test_definition_bridge_rejects_other_run_or_reference(history_case: HistoryCase, change):
    reader = readers.DevelopmentHistoryReader(history_case.database, history_case.snapshot)
    with history_case.session() as session:
        with reader.publication_scope(session, RUN_ID, REFERENCE_JSON):
            with pytest.raises(ValueError, match="development_history_scope_mismatch"):
                invoke(reader, session, **change)


def test_definition_bridge_rejects_other_reader(history_case: HistoryCase) -> None:
    reader = readers.DevelopmentHistoryReader(history_case.database, history_case.snapshot)
    foreign = readers.DevelopmentHistoryReader(history_case.database, history_case.snapshot)
    with history_case.session() as session:
        with reader.publication_scope(session, RUN_ID, REFERENCE_JSON):
            with pytest.raises(ValueError, match="development_history_scope_mismatch"):
                invoke(foreign, session)


def test_definition_bridge_rejects_other_session(history_case: HistoryCase) -> None:
    reader = readers.DevelopmentHistoryReader(history_case.database, history_case.snapshot)
    with history_case.session() as session:
        with reader.publication_scope(session, RUN_ID, REFERENCE_JSON):
            with history_case.database.session() as foreign:
                with pytest.raises(ValueError, match="development_history_scope_mismatch"):
                    invoke(reader, foreign)


def test_missing_selection_cannot_become_original_definitions(history_case: HistoryCase) -> None:
    reader = readers.DevelopmentHistoryReader(history_case.database, history_case.snapshot)
    with history_case.session() as session:
        with reader.publication_scope(session, RUN_ID, REFERENCE_JSON):
            with pytest.raises(ValueError, match="development_history_snapshot_unavailable"):
                invoke(reader, session)


def test_bridge_functions_are_part_of_loaded_implementation_identity() -> None:
    functions = {row[0] for row in readers._implementation()}
    assert readers.DevelopmentHistoryReader.read_definition_views in functions
    assert readers._original_namespace in functions
    assert readers._consume_definition_views in functions
    assert readers._definition_source_values in functions
    assert readers._definition_helpers in functions
