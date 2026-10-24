"""绑定不一致、升级来源标签或缺原件，都不能回放匹配。"""

import json
from pathlib import Path

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.evaluation.replay_legacy import replay_legacy
from packages.core_v3.evaluation.replay_models import Outcome
from packages.core_v3.evaluation.replay_store import file_ref
from tests.v3.evaluation.replay_fixtures import legacy_recording


def test_complete_correlated_failure_preserves_separate_errors_and_trust(tmp_path: Path) -> None:
    spec = legacy_recording(tmp_path)
    assert replay_legacy(tmp_path, spec) == Outcome(
        kind="error",
        namespace="legacy_transport",
        code="synthetic_deadline",
        business_error="provider_timeout",
        consumed=3,
    )
    assert spec.trust_level == "request_correlated_unverified"


@pytest.mark.parametrize(
    "field,value",
    [
        ("run_id", "another-run"),
        ("generation", 2),
        ("execution_request_hash", "f" * 64),
        ("request_id", "another-request"),
    ],
)
def test_altered_context_cannot_become_a_matched_recording(
    tmp_path: Path, field: str, value: str | int
) -> None:
    spec = legacy_recording(tmp_path)
    path = tmp_path / spec.observations[-1].path
    payload = json.loads(path.read_bytes())
    payload["context"][field] = value
    path.write_text(json.dumps(payload), encoding="utf-8")
    spec = spec.model_copy(
        update={"observations": (*spec.observations[:-1], file_ref(tmp_path, path))}
    )
    with pytest.raises(CoreError):
        replay_legacy(tmp_path, spec)


@pytest.mark.parametrize(
    "variant", ["verified_label", "wrong_failure", "missing_binding", "result_present", "reordered"]
)
def test_unsupported_or_unproven_recordings_do_not_pass(tmp_path: Path, variant: str) -> None:
    spec = legacy_recording(tmp_path)
    if variant == "missing_binding":
        (tmp_path / spec.bindings[1].original.path).unlink()
    elif variant == "reordered":
        spec = spec.model_copy(update={"observations": tuple(reversed(spec.observations))})
    else:
        ref = spec.link if variant == "result_present" else spec.observations[-1]
        path = tmp_path / ref.path
        payload = json.loads(path.read_bytes())
        if variant == "verified_label":
            payload["trust_level"] = "verified_native"
        elif variant == "wrong_failure":
            payload["error"]["error_code"] = "provider_other"
        else:
            payload["result_ref"] = "actually-returned-result"
        path.write_text(json.dumps(payload), encoding="utf-8")
        changed = file_ref(tmp_path, path)
        spec = spec.model_copy(
            update={"link": changed}
            if variant == "result_present"
            else {"observations": (*spec.observations[:-1], changed)}
        )
    with pytest.raises(CoreError):
        replay_legacy(tmp_path, spec)
