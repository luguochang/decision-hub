"""Synthetic archived quotes + real SQLite issuance; source guard stub is unit-only."""

from dataclasses import replace
from typing import Any

import pytest
from manual_preparation_support import actual_payload as actual_payload
from manual_preparation_support import prepare_selection, read_book
from manual_preparation_support import selection_case as selection_case
from manual_preparation_support import source_boundary as source_boundary
from packages.kernel.decision_hub_kernel.persistence.original_preparation import (
    begin_immediate,
    prepare_originals,
)
from tests.decision_product.test_okx_perpetual_original import NOW
from tests.decision_product.test_okx_perpetual_original import (
    persisted_original as persisted_original,
)
from tests.decision_product.test_perpetual_paper import book, service
from tests.decision_product.test_perpetual_paper import runtime as runtime

from packages.kernel.decision_hub_kernel.application import perpetual_paper as paper


def test_real_reader_issues_one_parent_and_exact_selected_member(runtime: Any) -> None:
    book(runtime)
    prepared = service(runtime).prepare_quote_bundle(
        lambda session, reader: ({"entry": "original"}, read_book(runtime, reader))
    )
    assert prepared.value.value == {"entry": "original"}
    with runtime[0].session() as session:
        begin_immediate(session)
        assert paper.require_prepared_quote(session, prepared) is prepared.value.quote
        prepared.verify_after_writes(session)


@pytest.mark.parametrize("attack", ["clone", "foreign", "mutate"])
def test_operation_cannot_select_unread_or_changed_quote(runtime: Any, attack: str) -> None:
    book(runtime)
    svc = service(runtime)
    foreign = svc.prepare_quote(instrument_ref=runtime[3], capture_id="book", cutoff=NOW).value

    def operation(session: Any, reader: Any) -> Any:
        quote = read_book(runtime, reader)
        if attack == "clone":
            quote = replace(quote)
        elif attack == "foreign":
            quote = foreign
        else:
            object.__setattr__(quote.book, "bid", "1")
        return {}, quote

    with pytest.raises(ValueError, match="quote_bundle_member"):
        svc.prepare_quote_bundle(operation)


def test_saved_reader_expires_when_operation_returns(runtime: Any) -> None:
    book(runtime)
    saved: list[Any] = []

    def operation(session: Any, reader: Any) -> Any:
        saved.append(reader)
        return {}, read_book(runtime, reader)

    service(runtime).prepare_quote_bundle(operation)
    with pytest.raises(ValueError, match="quote_bundle_reader_closed"):
        read_book(runtime, saved[0])


@pytest.mark.parametrize("attack", ["parent", "bundle", "member", "hash"])
def test_issued_parent_bundle_and_member_cannot_be_replaced(runtime: Any, attack: str) -> None:
    book(runtime)
    prepared = service(runtime).prepare_quote_bundle(
        lambda session, reader: ({}, read_book(runtime, reader))
    )
    if attack == "parent":
        prepared = replace(prepared)
    elif attack == "bundle":
        object.__setattr__(prepared, "value", replace(prepared.value))
    elif attack == "member":
        object.__setattr__(prepared.value, "quote", replace(prepared.value.quote))
    else:
        object.__setattr__(prepared.value.quote.book, "bid", "1")
    with runtime[0].session() as session:
        begin_immediate(session)
        with pytest.raises(ValueError, match="unissued|changed"):
            paper.require_prepared_quote(session, prepared)


def test_arbitrary_issued_parent_cannot_authorize_a_bare_quote(runtime: Any) -> None:
    book(runtime)
    svc = service(runtime)
    native = svc.prepare_quote(instrument_ref=runtime[3], capture_id="book", cutoff=NOW).value
    prepared = prepare_originals(runtime[0], lambda session: native)
    with runtime[0].session() as session:
        begin_immediate(session)
        with pytest.raises(ValueError, match="unissued"):
            paper.require_prepared_quote(session, prepared)


def test_one_snapshot_selects_second_quote_and_does_not_decode_bad_tail(
    selection_case: Any,
) -> None:
    prepared = prepare_selection(selection_case)
    value = prepared.value.value
    assert selection_case.calls == ["entry", "account", "observations"]
    assert value["selected_entry"]["ref"] == "eligible"
    assert [row["decision"] for row in value["proof"]] == [
        "not_strictly_after_eligible",
        "first_eligible",
    ]
    assert prepared.value.quote.book.capture_id == "eligible"
    assert sum("bundle_inputs" in row.statement for row in prepared.queries) == 5


@pytest.mark.parametrize(
    "kind", ["owner", "run", "settings", "account", "range", "raw", "early_raw", "phantom"]
)
def test_joint_readset_rejects_any_member_drift(selection_case: Any, kind: str) -> None:
    from sqlalchemy import text

    from packages.kernel.decision_hub_kernel.persistence.db import RawCaptureRecord

    prepared = prepare_selection(selection_case)
    with selection_case.service.database.session() as session:
        if kind in {"raw", "early_raw"}:
            session.get(
                RawCaptureRecord, "early" if kind == "early_raw" else "eligible"
            ).body_hash = "0" * 64
        elif kind == "phantom":
            session.execute(text("INSERT INTO bundle_inputs VALUES ('range_later', 'changed')"))
        else:
            session.execute(
                text("UPDATE bundle_inputs SET value='changed' WHERE kind=:kind"), {"kind": kind}
            )
    with selection_case.service.database.session() as session:
        begin_immediate(session)
        with pytest.raises(ValueError, match="changed"):
            paper.require_prepared_quote(session, prepared)


def test_future_observation_is_not_silently_skipped(selection_case: Any) -> None:
    from datetime import timedelta

    selection_case.rows[0]["cutoff"] = selection_case.now + timedelta(microseconds=1)
    with pytest.raises(ValueError, match="quote_not_yet_known"):
        prepare_selection(selection_case)


def test_no_eligible_quote_cannot_authorize_a_quote(selection_case: Any) -> None:
    selection_case.rows[:] = selection_case.rows[:1]
    prepared = prepare_selection(selection_case)
    assert prepared.value.quote is None
    assert prepared.value.value["selected_entry"] is None
    with selection_case.service.database.session() as session:
        begin_immediate(session)
        with pytest.raises(ValueError, match="unissued"):
            paper.require_prepared_quote(session, prepared)


def test_same_preparation_cannot_be_used_with_its_read_session_or_another_engine(
    runtime: Any,
) -> None:
    from packages.kernel.decision_hub_kernel.persistence.db import Database

    book(runtime)
    sessions: list[Any] = []

    def operation(session: Any, reader: Any) -> Any:
        sessions.append(session)
        return {}, read_book(runtime, reader)

    prepared = service(runtime).prepare_quote_bundle(operation)
    with pytest.raises(ValueError, match="original_preparation_unissued"):
        paper.require_prepared_quote(sessions[0], prepared)
    other = Database("sqlite:///:memory:")
    try:
        with other.session() as session:
            with pytest.raises(ValueError, match="original_preparation_unissued"):
                paper.require_prepared_quote(session, prepared)
    finally:
        other.engine.dispose()


def test_operation_exception_closes_reader_and_does_not_issue(runtime: Any) -> None:
    book(runtime)
    saved: list[Any] = []
    error = RuntimeError("unit_cancelled")

    def operation(session: Any, reader: Any) -> Any:
        saved.append(reader)
        read_book(runtime, reader)
        raise error

    before = set(paper._ISSUED_QUOTE_BUNDLES)
    with pytest.raises(RuntimeError) as caught:
        service(runtime).prepare_quote_bundle(operation)
    assert caught.value is error
    assert set(paper._ISSUED_QUOTE_BUNDLES) == before
    with pytest.raises(ValueError, match="reader_closed"):
        read_book(runtime, saved[0])


def test_selection_uses_exactly_one_real_preparer(
    selection_case: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = paper.prepare_originals
    calls: list[Any] = []

    def prepare(database: Any, operation: Any) -> Any:
        calls.append(database)
        return original(database, operation)

    monkeypatch.setattr(paper, "prepare_originals", prepare)
    prepare_selection(selection_case)
    assert calls == [selection_case.service.database]


def test_checkpoint_exception_does_not_select_or_issue(selection_case: Any) -> None:
    from packages.kernel.decision_hub_kernel.application.perpetual_manual_preparation import (
        prepare_manual_execution,
    )

    error = RuntimeError("unit_checkpoint_cancel")

    def stop() -> None:
        raise error

    with pytest.raises(RuntimeError) as caught:
        prepare_manual_execution(
            selection_case.service,
            selection_case.intent,
            selection_case.command,
            selection_case.now,
            checkpoint=stop,
        )
    assert caught.value is error
    with selection_case.service.database.session() as session:
        from sqlalchemy import text

        assert session.execute(text("SELECT COUNT(*) FROM bundle_inputs")).scalar() == 5


def test_advice_session_reader_matches_public_projection_without_opening_another(
    runtime: Any,
) -> None:
    from tests.decision_product.test_perpetual_paper import partition

    from packages.kernel.decision_hub_kernel.application.perpetual_advice_query import (
        PerpetualAdviceQuery,
    )

    parameters = dict(
        **partition().model_dump(mode="json"),
        expected_settings_ref="missing",
        expected_settings_hash="a" * 64,
        expected_settings_state_version=1,
    )
    public = PerpetualAdviceQuery(runtime[0], now=lambda: NOW).current("owner", **parameters)
    with runtime[0].session() as session:
        actual = PerpetualAdviceQuery(None, now=lambda: NOW).current_in_session(
            session, "owner", **parameters
        )
    assert actual == public
    assert actual["status"] == "settings_changed"


@pytest.mark.parametrize("attack", ["replace", "mutate", "no_quote"])
def test_bundle_business_values_cannot_change_after_issuance(runtime: Any, attack: str) -> None:
    book(runtime)
    prepared = service(runtime).prepare_quote_bundle(
        lambda session, reader: (
            {"ledger": {"cash": "100"}},
            None if attack == "no_quote" else read_book(runtime, reader),
        )
    )
    if attack == "replace":
        object.__setattr__(prepared.value, "value", {"ledger": {"cash": "100"}})
    else:
        prepared.value.value["ledger"]["cash"] = "101"
    with runtime[0].session() as session:
        begin_immediate(session)
        with pytest.raises(ValueError, match="changed"):
            if attack == "no_quote":
                paper.require_prepared_bundle(session, prepared)
            else:
                paper.require_prepared_quote(session, prepared)


@pytest.mark.parametrize("bad", ["horizon", "version", "clock"])
def test_public_advice_validates_before_database_session_failure(bad: str) -> None:
    from tests.decision_product.test_perpetual_paper import partition

    from packages.kernel.decision_hub_kernel.application.perpetual_advice_query import (
        PerpetualAdviceQuery,
    )

    parameters = dict(
        **partition().model_dump(mode="json"),
        expected_settings_ref="missing",
        expected_settings_hash="a" * 64,
        expected_settings_state_version=1,
    )

    class BrokenDatabase:
        def session(self) -> Any:
            raise RuntimeError("database_session_failed")

    def clock() -> Any:
        return NOW.replace(tzinfo=None) if bad == "clock" else NOW

    if bad == "horizon":
        parameters["horizon"] = "48h"
    elif bad == "version":
        parameters["expected_settings_state_version"] = True
    with pytest.raises(ValueError, match="query_invalid|timezone_required"):
        PerpetualAdviceQuery(BrokenDatabase(), now=clock).current("owner", **parameters)


@pytest.mark.parametrize("selected", [False, True])
def test_post_write_payload_change_rejects_and_rolls_back(runtime: Any, selected: bool) -> None:
    from sqlalchemy import text

    book(runtime)
    prepared = service(runtime).prepare_quote_bundle(
        lambda session, reader: (
            {"ledger": {"cash": "100"}},
            read_book(runtime, reader) if selected else None,
        )
    )
    with runtime[0].session() as session:
        session.execute(text("CREATE TABLE pending_result (value TEXT)"))
    with pytest.raises(ValueError, match="changed"):
        with runtime[0].session() as session:
            begin_immediate(session)
            paper.require_prepared_bundle(session, prepared)
            session.execute(text("INSERT INTO pending_result VALUES ('must_rollback')"))
            prepared.value.value["ledger"]["cash"] = "101"
            paper.verify_prepared_bundle_after_writes(session, prepared)
    with runtime[0].session() as session:
        assert session.execute(text("SELECT COUNT(*) FROM pending_result")).scalar() == 0


def test_real_protocol_ledger_and_episode_payload_types_are_supported(
    runtime: Any, actual_payload: Any
) -> None:
    prepared = service(runtime).prepare_quote_bundle(lambda session, reader: (actual_payload, None))
    with runtime[0].session() as session:
        begin_immediate(session)
        assert paper.require_prepared_bundle(session, prepared).value is actual_payload


def test_unknown_business_value_is_not_stringified(runtime: Any) -> None:
    with pytest.raises(ValueError, match="bundle_value_unsupported"):
        service(runtime).prepare_quote_bundle(lambda session, reader: ({"unknown": object()}, None))


def test_entry_clock_precedes_source_capture(
    selection_case: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import timedelta

    clock = [selection_case.now]
    selection_case.service.clock = lambda: clock[0]
    times: list[Any] = []
    original_entry = selection_case.service._prepare

    def entry(*args: Any, **kwargs: Any) -> Any:
        times.append(kwargs.pop("at", None) or selection_case.service.clock())
        return original_entry(*args, **kwargs)

    original = paper.prepare_originals

    def capture(database: Any, operation: Any) -> Any:
        clock[0] += timedelta(seconds=1)
        return original(database, operation)

    selection_case.service._prepare = entry
    monkeypatch.setattr(paper, "prepare_originals", capture)
    prepare_selection(selection_case)
    assert times == [selection_case.now]


def test_preparer_return_cannot_seed_a_changed_business_value(
    runtime: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = paper.prepare_originals

    def altered(database: Any, operation: Any) -> Any:
        parent = original(database, operation)
        parent.value.value["cash"] = "101"
        return parent

    monkeypatch.setattr(paper, "prepare_originals", altered)
    with pytest.raises(ValueError, match="bundle_value_changed"):
        service(runtime).prepare_quote_bundle(lambda session, reader: ({"cash": "100"}, None))
