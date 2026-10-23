"""导出可独立验证的研究状态；只携带显式引用，不生成未完成的研究结论。"""

import base64
import hashlib
import json
import os
from collections.abc import Callable, Sequence
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.reporting.snapshot_models import (
    ResearchSnapshot,
    SnapshotArtifact,
    SnapshotBody,
    SnapshotLogEntry,
    SnapshotRun,
    SnapshotSessionLog,
    canonical_bytes,
)
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.session_log import SessionLogStore
from packages.core_v3.research.state_machine import JsonValue, ResearchRun


def _mismatch() -> CoreError:
    return CoreError(
        ErrorCode.REPLAY_MISMATCH, "研究快照内容或完整性校验不一致。", reason="snapshot_invalid"
    )


def _now() -> datetime:
    return datetime.now(UTC)


def _artifact(store: ArtifactStore, observation_id: str) -> SnapshotArtifact:
    observation = store.get_observation(observation_id)
    if observation is None:
        raise CoreError(
            ErrorCode.FEATURE_NOT_FOUND,
            "未找到快照引用的来源观察。",
            observation_id=observation_id,
            reason="artifact_observation_not_found",
        )
    content = store.read(observation.content_sha256)
    return SnapshotArtifact.model_validate(
        {
            **asdict(observation),
            "byte_length": len(content),
            "content_b64": base64.b64encode(content).decode("ascii"),
        }
    )


def _logs(store: SessionLogStore | None, session_id: str) -> SnapshotSessionLog:
    entries = () if store is None else store.read(session_id)
    status = "not_supplied" if store is None else "available" if entries else "empty"
    return SnapshotSessionLog.model_validate(
        {
            "session_id": session_id,
            "availability": status,
            "entries": tuple(
                SnapshotLogEntry.model_validate({**asdict(entry), "event": entry.event})
                for entry in entries
            ),
        }
    )


def build_snapshot(
    run: ResearchRun,
    artifacts: ArtifactStore,
    observation_ids: Sequence[str],
    *,
    session_logs: SessionLogStore | None = None,
    session_ids: Sequence[str] = (),
    clock: Callable[[], datetime] = _now,
) -> ResearchSnapshot:
    if len(set(observation_ids)) != len(observation_ids) or len(set(session_ids)) != len(
        session_ids
    ):
        raise _mismatch()
    try:
        body = SnapshotBody(
            capture_kind="research_snapshot",
            run=SnapshotRun.model_validate(asdict(run)),
            generated_at=clock(),
            artifacts=tuple(_artifact(artifacts, key) for key in observation_ids),
            session_logs=tuple(_logs(session_logs, key) for key in session_ids),
        )
        digest = hashlib.sha256(canonical_bytes(body.model_dump(mode="json"))).hexdigest()
        return ResearchSnapshot(schema_version=1, body=body, body_sha256=digest)
    except (ValidationError, ValueError, TypeError, UnicodeError, RecursionError):
        raise _mismatch() from None


def _validated(snapshot: ResearchSnapshot) -> ResearchSnapshot:
    try:
        return ResearchSnapshot.model_validate(snapshot.model_dump(mode="python", warnings="error"))
    except (ValidationError, ValueError, TypeError, UnicodeError, RecursionError):
        raise _mismatch() from None


def write_snapshot(snapshot: ResearchSnapshot, path: Path) -> None:
    snapshot = _validated(snapshot)
    data = canonical_bytes(snapshot.model_dump(mode="json"))
    if path.is_symlink() or path.is_dir():
        raise _mismatch()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
    except FileExistsError:
        if path.read_bytes() != data:
            raise _mismatch() from None


def _unique_pairs(pairs: list[tuple[str, JsonValue]]) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("快照包含重复 JSON 字段。")
        result[key] = value
    return result


def load_snapshot(path: Path) -> ResearchSnapshot:
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        raise CoreError(
            ErrorCode.FEATURE_NOT_FOUND, "未找到研究快照。", reason="snapshot_not_found"
        ) from None
    try:
        json.loads(data, object_pairs_hook=_unique_pairs)
        return ResearchSnapshot.model_validate_json(data)
    except (ValidationError, ValueError, TypeError, UnicodeError, RecursionError):
        raise _mismatch() from None
