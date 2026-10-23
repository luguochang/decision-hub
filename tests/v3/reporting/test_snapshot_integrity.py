"""逐项破坏快照并重算外层哈希，确认离线加载仍校验内部证据。"""

import hashlib
import json
from pathlib import Path
from typing import cast

import pytest
from pydantic import ValidationError

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.reporting.snapshot import build_snapshot, load_snapshot, write_snapshot
from packages.core_v3.reporting.snapshot_models import ResearchSnapshot, canonical_bytes
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.state_machine import JsonValue, ResearchStore

from .test_snapshot import AS_OF, GENERATED_AT, RAW, sample_snapshot


def obj(value: JsonValue) -> dict[str, JsonValue]:
    assert isinstance(value, dict)
    return value


def first(value: JsonValue) -> dict[str, JsonValue]:
    assert isinstance(value, list)
    return obj(value[0])


def mutate(payload: dict[str, JsonValue], case: str) -> None:
    body = obj(payload["body"])
    artifact = first(body["artifacts"])
    session = first(body["session_logs"])
    entry = first(session["entries"])
    mutations: dict[str, tuple[dict[str, JsonValue], str, JsonValue]] = {
        "version_unknown": (payload, "schema_version", 2),
        "version_bool": (payload, "schema_version", True),
        "version_float": (payload, "schema_version", 1.0),
        "artifact_base64": (artifact, "content_b64", "%%%invalid%%%"),
        "artifact_length": (artifact, "byte_length", 999),
        "artifact_hash": (artifact, "content_sha256", "0" * 64),
        "artifact_source": (artifact, "source_uri", "synthetic://different"),
        "observation_hash": (artifact, "observation_id", "0" * 64),
        "run_naive_asof": (obj(body["run"]), "as_of", "2026-01-01T12:00:00"),
        "generated_naive": (body, "generated_at", "2026-01-01T12:01:00"),
        "log_event": (entry, "event", {"seq": 1, "type": "forged"}),
        "log_event_json": (entry, "event_json", "{}"),
        "log_event_seq": (entry, "event_seq", 2),
        "log_entry_hash": (entry, "entry_hash", "0" * 64),
        "log_prefix_hash": (entry, "prefix_hash", "0" * 64),
        "log_sequence": (entry, "sequence", 2),
        "log_session": (session, "session_id", "different"),
        "log_status": (session, "availability", "empty"),
        "extra_field": (artifact, "invented", 1),
    }
    if case == "version_missing":
        del payload["schema_version"]
    elif case == "body_field_missing":
        del body["capture_kind"]
    elif case == "run_checkpoint_missing":
        del obj(body["run"])["checkpoint"]
    elif case == "artifact_metadata_missing":
        del artifact["source_id"]
    elif case == "log_hash_missing":
        del entry["entry_hash"]
    else:
        target, field, value = mutations[case]
        target[field] = value


@pytest.mark.parametrize(
    "case",
    [
        "version_unknown",
        "version_bool",
        "version_float",
        "version_missing",
        "body_field_missing",
        "run_checkpoint_missing",
        "artifact_metadata_missing",
        "log_hash_missing",
        "artifact_base64",
        "artifact_length",
        "artifact_hash",
        "artifact_source",
        "observation_hash",
        "run_naive_asof",
        "generated_naive",
        "log_event",
        "log_event_json",
        "log_event_seq",
        "log_entry_hash",
        "log_prefix_hash",
        "log_sequence",
        "log_session",
        "log_status",
        "extra_field",
    ],
)
def test_load_validates_nested_metadata_and_originals_even_if_body_hash_is_recomputed(
    tmp_path: Path, case: str
) -> None:
    snapshot = sample_snapshot(tmp_path)
    payload = cast("dict[str, JsonValue]", snapshot.model_dump(mode="json"))
    mutate(payload, case)
    payload["body_sha256"] = hashlib.sha256(canonical_bytes(payload["body"])).hexdigest()
    path = tmp_path / "altered.json"
    path.write_bytes(canonical_bytes(payload))
    with pytest.raises(CoreError) as caught:
        load_snapshot(path)
    assert caught.value.code is ErrorCode.REPLAY_MISMATCH


def test_body_hash_and_duplicate_json_fields_are_checked(tmp_path: Path) -> None:
    snapshot = sample_snapshot(tmp_path)
    payload = snapshot.model_dump(mode="json")
    payload["body"]["run"]["checkpoint"]["forged"] = True
    path = tmp_path / "changed-body.json"
    path.write_bytes(canonical_bytes(payload))
    with pytest.raises(CoreError):
        load_snapshot(path)
    original = canonical_bytes(snapshot.model_dump(mode="json"))
    path.write_bytes(b'{"schema_version":1,' + original[1:])
    with pytest.raises(CoreError):
        load_snapshot(path)


def test_models_are_frozen_and_write_revalidates_mutable_checkpoint(tmp_path: Path) -> None:
    snapshot = sample_snapshot(tmp_path)
    with pytest.raises(ValidationError):
        snapshot.body.run.run_id = "changed"
    snapshot.body.run.checkpoint["changed"] = True
    with pytest.raises(CoreError):
        write_snapshot(snapshot, tmp_path / "invalid.json")
    assert not (tmp_path / "invalid.json").exists()


def test_same_original_with_two_observations_keeps_both_provenance_records(tmp_path: Path) -> None:
    sample_snapshot(tmp_path)
    store = ResearchStore(tmp_path / "source.sqlite3")
    run = store.get_run("synthetic:run")
    assert run is not None
    artifacts = ArtifactStore(store.db_path, tmp_path / "originals")
    left = artifacts.put(
        RAW,
        source_id="synthetic:left",
        source_uri="synthetic://left",
        known_at=AS_OF.replace(hour=11),
        media_type="application/json",
    )
    right = artifacts.put(
        RAW,
        source_id="synthetic:right",
        source_uri="synthetic://right",
        known_at=AS_OF.replace(hour=11),
        media_type="application/json",
    )
    snapshot = build_snapshot(
        run, artifacts, [left.observation_id, right.observation_id], clock=lambda: GENERATED_AT
    )
    assert len(snapshot.body.artifacts) == 2
    assert snapshot.body.artifacts[0].content_sha256 == snapshot.body.artifacts[1].content_sha256
    assert snapshot.body.artifacts[0].observation_id != snapshot.body.artifacts[1].observation_id


def test_builder_does_not_export_tampered_original_bytes(tmp_path: Path) -> None:
    original_snapshot = sample_snapshot(tmp_path)
    store = ResearchStore(tmp_path / "source.sqlite3")
    run = store.get_run("synthetic:run")
    assert run is not None
    artifacts = ArtifactStore(store.db_path, tmp_path / "originals")
    item = original_snapshot.body.artifacts[0]
    (artifacts.directory / item.content_sha256).write_bytes(b"synthetic altered original")
    with pytest.raises(CoreError) as caught:
        build_snapshot(run, artifacts, [item.observation_id])
    assert caught.value.code is ErrorCode.REPLAY_MISMATCH


def test_nonfinite_checkpoint_json_cannot_be_loaded(tmp_path: Path) -> None:
    snapshot = sample_snapshot(tmp_path)
    payload = snapshot.model_dump(mode="json")
    payload["body"]["run"]["checkpoint"]["bad"] = float("nan")
    path = tmp_path / "nan.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(CoreError):
        load_snapshot(path)


def test_write_rejects_nonfinite_mutation_instead_of_serializing_it_as_null(tmp_path: Path) -> None:
    payload = sample_snapshot(tmp_path).model_dump(mode="json")
    payload["body"]["run"]["checkpoint"]["nullable"] = None
    payload["body_sha256"] = hashlib.sha256(canonical_bytes(payload["body"])).hexdigest()
    snapshot = ResearchSnapshot.model_validate_json(canonical_bytes(payload))
    snapshot.body.run.checkpoint["nullable"] = float("nan")
    with pytest.raises(CoreError):
        write_snapshot(snapshot, tmp_path / "must-not-normalize.json")
    assert not (tmp_path / "must-not-normalize.json").exists()


def test_load_enforces_asof_even_with_valid_rehashed_observation_identity(tmp_path: Path) -> None:
    payload = cast("dict[str, JsonValue]", sample_snapshot(tmp_path).model_dump(mode="json"))
    body = obj(payload["body"])
    artifact = first(body["artifacts"])
    artifact["known_at"] = AS_OF.isoformat().replace("+00:00", "Z")
    metadata = {
        key: artifact[key]
        for key in (
            "content_sha256",
            "source_id",
            "source_uri",
            "known_at",
            "media_type",
        )
    }
    metadata["known_at"] = AS_OF.isoformat(timespec="microseconds")
    artifact["observation_id"] = hashlib.sha256(canonical_bytes(metadata)).hexdigest()
    payload["body_sha256"] = hashlib.sha256(canonical_bytes(body)).hexdigest()
    path = tmp_path / "equal-time.json"
    path.write_bytes(canonical_bytes(payload))
    with pytest.raises(CoreError) as caught:
        load_snapshot(path)
    assert caught.value.code is ErrorCode.REPLAY_MISMATCH


def test_write_rejects_nonstring_mutated_keys_before_json_normalization(tmp_path: Path) -> None:
    payload = sample_snapshot(tmp_path).model_dump(mode="json")
    payload["body"]["run"]["checkpoint"]["7"] = "synthetic:same-value"
    payload["body_sha256"] = hashlib.sha256(canonical_bytes(payload["body"])).hexdigest()
    snapshot = ResearchSnapshot.model_validate_json(canonical_bytes(payload))
    checkpoint = cast("dict[object, object]", snapshot.body.run.checkpoint)
    del checkpoint["7"]
    checkpoint[7] = "synthetic:same-value"
    with pytest.raises(CoreError):
        write_snapshot(snapshot, tmp_path / "must-not-normalize-key.json")
