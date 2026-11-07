"""Frozen protection policy authority, with real archived inputs and SQLite Task binding."""

import importlib
from copy import deepcopy

import pytest

from tests.decision_product.test_okx_perpetual_original import (
    persisted_original as persisted_original,
)
from tests.decision_product.test_perpetual_research_binding import (
    AT,
    MODULE,
    OWNER,
    factory_for,
    freeze,
)
from tests.decision_product.test_perpetual_research_binding import (
    binding_case as binding_case,
)

KEY = "prepare_protection_policy"
POLICY_REF = "decision-policy:prepare_protection_policy.v1"


def api():
    return importlib.import_module(MODULE)


def expected_entry(admission):
    body = dict(
        schema_version="perpetual-protection-prepare-policy.v1",
        scope="ordinary_open",
        declaration_codec="perpetual-protection-declaration.v1",
        instrument_id=admission["partition"]["instrument_id"],
        instrument_ref=admission["context"]["instrument_ref"],
        task_target_ref=admission["candidate_target_ref"],
        permitted_reference_price_types=["trade"],
    )
    return {"body": body, "ref": api()._ref(POLICY_REF, body)}


def original_admission(case):
    # Issue the legacy no-policy shape; reading afterward uses the real new reader.
    service = api().PerpetualResearchBindingService(case["db"], case["source"], now=lambda: AT)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(api(), "_prepare_protection_policy", lambda *args: None)
        service.freeze_admission(
            run_id=case["run_id"], owner_id=OWNER, partition=case["settings"].partition,
            capture_ids=case["ids"], as_of=AT, valid_until=AT.replace(hour=14, second=10),
        )
    with case["db"].session() as session:
        return api()._read(session, case["run_id"], api().ADMISSION_ROLE)[0]


def replace_row(session, run_id, body):
    row = api()._row(session, run_id, api().ADMISSION_ROLE)
    row.payload_json = api().canonical(body)
    row.payload_hash = api().canonical_hash(body)
    session.flush()


def test_new_admission_freezes_exact_policy_and_passes_original_reader(binding_case):
    service, ref = freeze(binding_case)
    with binding_case["db"].session() as session:
        admission = service.read_admission_in_session(session, binding_case["run_id"])
    assert admission["policies"].get(KEY) == expected_entry(admission)
    assert admission["schema_version"] == "perpetual-research-admission.v1"
    assert ref.hash == api().canonical_hash(admission)
    assert "max_reference_age_seconds" not in admission["policies"][KEY]["body"]


def test_legacy_original_bytes_refs_and_task_replay_remain_identical(binding_case, tmp_path):
    legacy = original_admission(binding_case)
    assert KEY not in legacy["policies"]
    with binding_case["db"].session() as session:
        row = api()._row(session, binding_case["run_id"], api().ADMISSION_ROLE)
        before = row.payload_json, row.payload_hash, row.output_id
    factory, _ = factory_for(binding_case, tmp_path)
    request = factory.build(binding_case["event_id"], binding_case["run_id"])
    with binding_case["db"].session() as session:
        result = api().read_perpetual_research_binding_in_session(session, request)
        row = api()._row(session, binding_case["run_id"], api().ADMISSION_ROLE)
        assert (row.payload_json, row.payload_hash, row.output_id) == before
        assert api().canonical(legacy) == before[0]
        assert api().canonical_hash(legacy) == before[1]
        assert result["materials"]["policies"] == legacy["policies"]
    assert factory.build(binding_case["event_id"], binding_case["run_id"]) == request


def test_rehashed_policy_tampering_is_rejected_by_real_original_reader(binding_case):
    legacy = original_admission(binding_case)
    for change in (
        "inner_version", "codec", "scope", "instrument_id", "instrument_ref",
        "target_ref", "price_type", "extra", "ref_name", "ref_hash", "null_entry",
    ):
        body = deepcopy(legacy)
        entry = expected_entry(body)
        policy = entry["body"]
        if change == "inner_version":
            policy["schema_version"] = "perpetual-protection-prepare-policy.v2"
        elif change == "codec":
            policy["declaration_codec"] = "perpetual-protection-declaration.v2"
        elif change == "scope":
            policy["scope"] = "all_actions"
        elif change == "instrument_id":
            policy["instrument_id"] = "okx:ETH-USDT-SWAP"
        elif change == "instrument_ref":
            policy["instrument_ref"] = {"ref": "wrong-original", "hash": "1" * 64}
        elif change == "target_ref":
            policy["task_target_ref"] = {"ref": "wrong-target", "hash": "1" * 64}
        elif change == "price_type":
            policy["permitted_reference_price_types"] = ["mark"]
        elif change == "extra":
            policy["max_reference_age_seconds"] = 600
        entry["ref"] = api()._ref(POLICY_REF, policy)
        if change == "ref_name":
            entry["ref"]["ref"] = "wrong-policy"
        elif change == "ref_hash":
            entry["ref"]["hash"] = "0" * 64
        body["policies"][KEY] = None if change == "null_entry" else entry
        with binding_case["db"].session() as session:
            replace_row(session, binding_case["run_id"], body)
            with pytest.raises(ValueError, match="perpetual_research_protection_policy_invalid"):
                api().PerpetualResearchBindingService(
                    binding_case["db"], binding_case["source"], now=lambda: AT,
                ).read_admission_in_session(session, binding_case["run_id"])

def test_new_policy_changes_admission_ref_not_original_task_hash(binding_case, tmp_path):
    factory, _ = factory_for(binding_case, tmp_path)
    request = factory.build(binding_case["event_id"], binding_case["run_id"])
    with binding_case["db"].session() as session:
        result = api().read_perpetual_research_binding_in_session(session, request)
    admission = result["admission"]
    assert admission["policies"].get(KEY) == expected_entry(admission)
    legacy = deepcopy(admission)
    del legacy["policies"][KEY]
    assert result["admission_ref"]["hash"] != api().canonical_hash(legacy)
    assert result["materials"]["original_task_hash"] == api().canonical_hash(
        request.model_dump(mode="json")
    )


def test_frozen_task_binding_prevents_legacy_downgrade_or_rebinding(
    binding_case, tmp_path,
):
    factory, _ = factory_for(binding_case, tmp_path)
    request = factory.build(binding_case["event_id"], binding_case["run_id"])
    for change in ("remove_policy", "binding_admission_ref", "task_hash"):
        with binding_case["db"].session() as session:
            admission, _ = api()._read(session, request.run_id, api().ADMISSION_ROLE)
            if change == "remove_policy":
                assert KEY in admission["policies"]
                del admission["policies"][KEY]
                replace_row(session, request.run_id, admission)
                error = "perpetual_research_task_admission_mismatch"
            else:
                row = api()._row(session, request.run_id, api().TASK_BINDING_ROLE)
                body, _ = api()._read(session, request.run_id, api().TASK_BINDING_ROLE)
                if change == "task_hash":
                    body["original_task_hash"] = "0" * 64
                    error = "perpetual_research_task_original_changed"
                else:
                    body["admission_ref"]["hash"] = "0" * 64
                    error = "perpetual_research_task_admission_mismatch"
                row.payload_json = api().canonical(body)
                row.payload_hash = api().canonical_hash(body)
                session.flush()
            before = session.connection().exec_driver_sql("SELECT total_changes()").scalar_one()
            with pytest.raises(ValueError, match=error):
                api().read_perpetual_research_binding_in_session(session, request)
            assert (
                session.connection().exec_driver_sql("SELECT total_changes()").scalar_one()
                == before
            )
            session.rollback()

@pytest.mark.parametrize("instrument,basis,enabled", [
    ("okx:BTC-USDT-SWAP", "trade_1m_close", True),
    ("okx:ETH-USDT-SWAP", "trade_1m_close", True),
    ("okx:BTC-USDT-SWAP", "mark_1m_close", False),
    ("okx:SOL-USDT-SWAP", "trade_1m_close", False),
])
def test_producer_scope_is_only_supported_trade_targets(instrument, basis, enabled):
    reference = {"ref": "instrument-original", "hash": "1" * 64}
    target_ref = {"ref": "target-original", "hash": "2" * 64}
    entry = api()._prepare_protection_policy(
        instrument, reference, {"price_basis": basis}, target_ref,
    )
    assert (entry is not None) is enabled
    if enabled:
        assert entry["body"]["instrument_ref"] == reference
        assert entry["body"]["task_target_ref"] == target_ref
        assert len(entry["body"]) == 7
