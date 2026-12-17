"""Candidate script controls only; no normal Root execution or physical DB."""
import ast
from contextlib import contextmanager
import hashlib
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

FILE = Path(__file__).resolve().parents[2] / "artifacts/core-goal-20261011/btc-retry57-candidate01/retry_btc57_once.py"
spec = importlib.util.spec_from_file_location("btc_retry57_candidate_controls", FILE)
script = importlib.util.module_from_spec(spec)
spec.loader.exec_module(script)


class Life:
    def __init__(self):
        self.reads, self.calls, self.expected = 0, [], []
        self.job = SimpleNamespace(request_id="private-request", generation=38, state_version=42, attempts=36)
    @contextmanager
    def _ro(self):
        self.reads += 1
        yield SimpleNamespace(get=lambda *args, **kw: self.job)
    def _retry_head49(self, session, run, **expected):
        self.expected.append((run, expected))
    def _retry_archive_proof49(self, session, job, **kwargs):
        assert kwargs == {"recovery_mode": script.MODE}
        return {"kind": "diagnostic_gap_all_owned_archives", "history": ["synthetic-event"]}
    def retry_unconfirmed(self, run, **expected):
        self.calls.append((run, expected))
        return {"run_id": run, "state": "queued", "generation": 39,
                "state_version": 43, "recovery_mode": script.MODE}


def test_two_native_preflights_then_exactly_one_normal_writer_call():
    life = Life()
    head, proof_sha = script.prepare_retry(life, object(), generation=38, version=42, attempts=36)
    assert life.reads == 2 and life.calls == [] and len(proof_sha) == 64
    result = script.retry_once(life, head)
    assert result == {"state": "queued", "generation": 39, "state_version": 43, "recovery_mode": script.MODE}
    assert len(life.calls) == 1
    assert life.calls[0][1] == {"expected_request": "private-request", "expected_generation": 38,
                              "expected_version": 42, "recovery_mode": script.MODE}


@pytest.mark.parametrize("field,value", [("generation", 39), ("state_version", 43), ("attempts", 37)])
def test_changed_original_target_never_calls_retry(field, value):
    life = Life()
    setattr(life.job, field, value)
    with pytest.raises(script.OperationRejected):
        script.prepare_retry(life, object(), generation=38, version=42, attempts=36)
    assert not life.calls


def test_independent_proof_change_is_rejected_before_write():
    life = Life()
    life._retry_archive_proof49 = lambda *args, **kwargs: {"kind": "diagnostic_gap_all_owned_archives", "history": [life.reads]}
    with pytest.raises(script.OperationRejected):
        script.prepare_retry(life, object(), generation=38, version=42, attempts=36)
    assert life.reads == 2 and not life.calls


def test_exception_and_unknown_commit_do_not_trigger_second_retry():
    life = Life()
    head, _ = script.prepare_retry(life, object(), generation=38, version=42, attempts=36)
    error = RuntimeError("SENSITIVE_SYNTHETIC_SENTINEL")
    def unknown(run, **expected):
        life.calls.append((run, expected))
        raise error
    life.retry_unconfirmed = unknown
    with pytest.raises(RuntimeError) as caught:
        script.retry_once(life, head)
    assert caught.value is error and len(life.calls) == 1
    assert script.failure_class(error) == "RuntimeError"
    assert "SENSITIVE" not in script.failure_class(error)


def test_pinned_inputs_reject_escape_and_changed_bytes(tmp_path):
    p = tmp_path / "receipt.json"
    p.write_bytes(b"{}")
    assert script.exact_input(tmp_path, "receipt.json", hashlib.sha256(b"{}").hexdigest())[1] == b"{}"
    with pytest.raises(script.OperationRejected):
        script.exact_input(tmp_path, "receipt.json", "0" * 64)
    with pytest.raises(script.OperationRejected):
        script.exact_input(tmp_path, "../receipt.json", "0" * 64)


def test_operator_wiring_uses_original_issuer_without_manual_sql_model_or_permission():
    text = FILE.read_text()
    tree = ast.parse(text)
    assert "_configure_retained_recipe_registry_from_normal_launch()" in text
    assert "create_managed_publication_bundle_service(database=database, repository_root=ROOT)" in text
    assert text.count("lifecycle.retry_unconfirmed(") == 1
    forbidden = {"exec_driver_sql", "execute", "process_one", "capture_and_prepare", "save_verified", "create_all", "initialize", "issue", "commit", "load_diagnostic"}
    assert not [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in forbidden]
    assert "str(error)" not in [ast.unparse(n) for n in ast.walk(tree) if isinstance(n, ast.Call)]
    assert "unknown_until_normal_readback" in text and "new_grant_issued\": False" in text
