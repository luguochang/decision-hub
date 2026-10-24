"""Synthetic manual edges + real private Windows handles; not Main admission."""

from __future__ import annotations

import os
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from manual_source_lease_support import AT, assert_released, fixture_operation, result_count
from manual_source_lease_support import manual_case as manual_case
from manual_source_lease_support import private_source as private_source
from sqlalchemy import text

from packages.kernel.decision_hub_kernel.application import perpetual_paper as paper
from packages.kernel.decision_hub_kernel.persistence.callback_source_lease import (
    callback_source_lease_scope,
)
from packages.kernel.decision_hub_kernel.persistence.original_preparation import begin_immediate

pytestmark = pytest.mark.skipif(os.name != "nt", reason="real Windows source sharing")


def terminal_result(*args: Any) -> dict[str, str]:
    return {"status": "old_terminal_result"}


def unchanged(value: Any) -> Any:
    return value


@pytest.mark.parametrize("outcome", ["commit", "rollback", "ack_unknown"])
def test_manual_holds_native_source_until_actual_transaction_exit(
    manual_case: Any, outcome: str
) -> None:
    case = manual_case
    case.mode = outcome
    if outcome == "commit":
        result = case.service.execute_intent(case.intent.id)
        assert result["status"] == "no_fill"
        assert result["reason"] == "no_eligible_quote_before_deadline"
    else:
        with pytest.raises(
            Exception, match="private_manual_cancelled|private_commit_ack_unknown|committed"
        ):
            case.service.execute_intent(case.intent.id)
    assert result_count(case) == (0 if outcome == "rollback" else 1)
    assert case.rollbacks == (1 if outcome == "rollback" else 0)
    assert case.commits == (0 if outcome == "rollback" else 1)
    assert len(case.parents) == len(case.leases) == 1
    assert case.entry_times == [AT]
    assert_released(case)
    if outcome != "rollback":
        assert case.service.execute_intent(case.intent.id)["status"] == "no_fill"
        assert len(case.parents) == len(case.leases) == 1
        assert result_count(case) == 1


def test_closed_manual_parent_cannot_authorize_another_writer(manual_case: Any) -> None:
    case = manual_case
    case.service.execute_intent(case.intent.id)
    with case.database.session() as session:
        begin_immediate(session)
        with pytest.raises(ValueError, match="source_changed"):
            paper.require_prepared_bundle(session, case.parents[0])


def test_two_intents_get_independent_full_pin_owners(manual_case: Any) -> None:
    case = manual_case
    case.service.execute_intent(case.intent.id)
    first = case.leases[0]
    case.intent.id = "second-lease-intent"
    case.service.execute_intent(case.intent.id)
    assert result_count(case) == 2
    assert len(case.leases) == len(case.parents) == 2
    assert case.leases[1] is not first
    assert all(not lease.defer_unselected_recipe_archives for lease in case.leases)
    assert_released(case)


@pytest.mark.parametrize("gate", ["future", "terminal", "pending_quote"])
def test_early_paths_keep_original_lifecycle(manual_case: Any, gate: str) -> None:
    case = manual_case
    if gate == "future":
        case.intent.eligible_at = AT + timedelta(seconds=1)
    elif gate == "terminal":
        case.service._terminal_entry = terminal_result
    else:
        case.intent.quote_deadline = AT + timedelta(seconds=1)
    result = case.service.execute_intent(case.intent.id)
    assert result == ({"status": "old_terminal_result"} if gate == "terminal" else None)
    assert result_count(case) == 0
    assert len(case.leases) == len(case.parents) == (1 if gate == "pending_quote" else 0)
    if gate == "pending_quote":
        assert_released(case)


def test_pin_cancellation_releases_partially_opened_files(manual_case: Any) -> None:
    case = manual_case

    def cancel() -> None:
        if case.leases and case.leases[-1]._files:
            raise case.failure

    with pytest.raises(RuntimeError) as caught:
        case.service.execute_intent(case.intent.id, checkpoint=cancel)
    assert caught.value is case.failure
    assert result_count(case) == 0
    assert not case.parents
    assert_released(case)


def test_none_lease_keeps_the_original_two_argument_preparer(
    manual_case: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = manual_case
    original = paper.prepare_originals
    calls: list[Any] = []

    def two_arguments(database: Any, operation: Any) -> Any:
        calls.append(database)
        return original(database, operation)

    monkeypatch.setattr(paper, "prepare_originals", two_arguments)
    parent = case.service.paper.prepare_quote_bundle(fixture_operation)
    assert parent.value.value == {"value": "original"}
    assert calls == [case.database]


@pytest.mark.parametrize("kind", ["fake", "deferred"])
def test_bundle_rejects_non_native_or_non_full_pin_lease(manual_case: Any, kind: str) -> None:
    case = manual_case
    if kind == "fake":
        lease = SimpleNamespace(pin=unchanged)
        with pytest.raises(ValueError, match="source_changed"):
            case.service.paper.prepare_quote_bundle(fixture_operation, source_lease=lease)
    else:
        with callback_source_lease_scope(defer_unselected_recipe_archives=True) as lease:
            with pytest.raises(ValueError, match="source_changed"):
                case.service.paper.prepare_quote_bundle(fixture_operation, source_lease=lease)


@pytest.mark.parametrize("change", ["sql", "inventory"])
def test_native_lease_does_not_replace_fresh_sql_or_source_checks(
    manual_case: Any, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    case = manual_case
    original = case.service.paper.prepare_quote_bundle

    def changed(*args: Any, **kwargs: Any) -> Any:
        parent = original(*args, **kwargs)
        if change == "sql":
            with case.database.session() as session:
                session.execute(text("UPDATE q033_inputs SET value='changed'"))
        else:
            case.source.with_name("added.py").write_bytes(b"# new inventory\n")
        return parent

    monkeypatch.setattr(case.service.paper, "prepare_quote_bundle", changed)
    with pytest.raises(ValueError, match="source_changed|readset_changed"):
        case.service.execute_intent(case.intent.id)
    assert result_count(case) == 0
    assert_released(case)


def test_supplied_lease_cannot_move_to_another_worker_thread(manual_case: Any) -> None:
    from threading import Thread

    case = manual_case
    errors: list[Exception] = []
    with callback_source_lease_scope() as lease:

        def foreign_worker() -> None:
            try:
                case.service.paper.prepare_quote_bundle(fixture_operation, source_lease=lease)
            except Exception as error:
                errors.append(error)

        thread = Thread(target=foreign_worker)
        thread.start()
        thread.join(timeout=3)
        assert not thread.is_alive()
        assert len(errors) == 1
        assert isinstance(errors[0], ValueError)
        assert str(errors[0]) == "original_preparation_source_changed"
    assert result_count(case) == 0
