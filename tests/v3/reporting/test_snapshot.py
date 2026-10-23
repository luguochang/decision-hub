"""快照用合成内容与真实临时 Store 验证，可复制到无数据库目录离线读取。"""

import json
import shutil
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.reporting.snapshot import build_snapshot, load_snapshot, write_snapshot
from packages.core_v3.reporting.snapshot_models import ResearchSnapshot
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.session_log import SessionLogStore
from packages.core_v3.research.state_machine import ResearchStage, ResearchStore

AS_OF = datetime(2026, 1, 1, 12, tzinfo=UTC)
GENERATED_AT = AS_OF + timedelta(minutes=1)
RAW = b'{"synthetic":true,"price":"12345678901234567890.000000000001"}'


def sample_snapshot(tmp_path: Path) -> ResearchSnapshot:
    db_path = tmp_path / "source.sqlite3"
    store = ResearchStore(db_path)
    run = store.create_run("synthetic:run", "BTC-USDT-PERP", "4h", AS_OF)
    run = store.transition(
        run.run_id,
        ResearchStage.PREPARE,
        {
            "prepared": {"synthetic": True, "price": "12345678901234567890.000000000001"},
            "evidence": {"synthetic": True, "items": []},
        },
        run.version,
    )
    artifacts = ArtifactStore(db_path, tmp_path / "originals")
    observation = artifacts.put(
        RAW,
        source_id="synthetic:source",
        source_uri="synthetic://source",
        known_at=AS_OF - timedelta(seconds=1),
        media_type="application/json",
    )
    logs = SessionLogStore(db_path)
    logs.append(
        "synthetic:session",
        [
            {"seq": 1, "type": "user/message", "data": {"synthetic": True}},
            {"seq": 3, "type": "assistant/message", "data": {"text": "合成测试内容"}},
        ],
    )
    return build_snapshot(
        run,
        artifacts,
        [observation.observation_id],
        session_logs=logs,
        session_ids=["synthetic:session"],
        clock=lambda: GENERATED_AT,
    )


def test_snapshot_reads_from_copied_file_after_source_database_is_moved(tmp_path: Path) -> None:
    snapshot = sample_snapshot(tmp_path)
    exported = tmp_path / "exported.json"
    write_snapshot(snapshot, exported)
    offline_dir = tmp_path / "offline"
    offline_dir.mkdir()
    copied = offline_dir / "research.json"
    shutil.copyfile(exported, copied)
    (tmp_path / "source.sqlite3").rename(tmp_path / "unavailable.sqlite3")
    loaded = load_snapshot(copied)
    assert loaded == snapshot
    assert loaded.body.run.run_id == "synthetic:run"
    assert loaded.body.run.stage is ResearchStage.PREPARE
    assert loaded.body.generated_at == GENERATED_AT
    assert loaded.body.capture_kind == "research_snapshot"
    assert "forecast" not in loaded.body.run.checkpoint
    assert "plan" not in loaded.body.run.checkpoint
    assert loaded.body.run.checkpoint["prepared"] == {
        "synthetic": True,
        "price": "12345678901234567890.000000000001",
    }
    assert loaded.body.artifacts[0].content_bytes() == RAW
    assert loaded.body.session_logs[0].availability == "available"
    assert [entry.event_seq for entry in loaded.body.session_logs[0].entries] == [1, 3]
    assert loaded.body.session_logs[0].entries[1].event["data"] == {"text": "合成测试内容"}


def test_write_is_same_bytes_idempotent_and_refuses_different_existing_content(
    tmp_path: Path,
) -> None:
    snapshot = sample_snapshot(tmp_path)
    path = tmp_path / "snapshot.json"
    write_snapshot(snapshot, path)
    before = path.stat().st_mtime_ns
    write_snapshot(snapshot, path)
    assert path.stat().st_mtime_ns == before
    path.write_bytes(b"synthetic damaged existing bytes")
    with pytest.raises(CoreError) as caught:
        write_snapshot(snapshot, path)
    assert caught.value.code is ErrorCode.REPLAY_MISMATCH
    assert path.read_bytes() == b"synthetic damaged existing bytes"


@pytest.mark.parametrize("instant", [AS_OF, AS_OF + timedelta(microseconds=1)])
def test_equal_or_future_observation_is_not_a_research_reference(
    tmp_path: Path, instant: datetime
) -> None:
    run = ResearchStore(tmp_path / "run.sqlite3").create_run("r", "ETH-USDT-PERP", "72h", AS_OF)
    artifacts = ArtifactStore(tmp_path / "artifact.sqlite3", tmp_path / "originals")
    observation = artifacts.put(
        RAW,
        source_id="synthetic:source",
        source_uri="synthetic://source",
        known_at=instant,
        media_type="application/json",
    )
    with pytest.raises(CoreError) as caught:
        build_snapshot(run, artifacts, [observation.observation_id], clock=lambda: GENERATED_AT)
    assert caught.value.code is ErrorCode.REPLAY_MISMATCH


def test_unknown_observation_and_missing_snapshot_are_explicit(tmp_path: Path) -> None:
    run = ResearchStore(tmp_path / "run.sqlite3").create_run("r", "ETH-USDT-PERP", "4h", AS_OF)
    artifacts = ArtifactStore(tmp_path / "artifact.sqlite3", tmp_path / "originals")
    with pytest.raises(CoreError) as caught:
        build_snapshot(run, artifacts, ["f" * 64])
    assert caught.value.code is ErrorCode.FEATURE_NOT_FOUND
    with pytest.raises(CoreError) as caught:
        load_snapshot(tmp_path / "missing.json")
    assert caught.value.code is ErrorCode.FEATURE_NOT_FOUND


def test_duplicate_observation_and_session_ids_are_rejected(tmp_path: Path) -> None:
    snapshot = sample_snapshot(tmp_path)
    run = ResearchStore(tmp_path / "source.sqlite3").get_run("synthetic:run")
    assert run is not None
    artifacts = ArtifactStore(tmp_path / "source.sqlite3", tmp_path / "originals")
    identity = snapshot.body.artifacts[0].observation_id
    with pytest.raises(CoreError):
        build_snapshot(run, artifacts, [identity, identity])
    with pytest.raises(CoreError):
        build_snapshot(run, artifacts, [], session_ids=["s", "s"])


def test_unavailable_and_empty_logs_are_explicit_not_fabricated(tmp_path: Path) -> None:
    store = ResearchStore(tmp_path / "source.sqlite3")
    run = store.create_run("r", "BTC-USDT-PERP", "24h", AS_OF)
    artifacts = ArtifactStore(store.db_path, tmp_path / "originals")
    unavailable = build_snapshot(run, artifacts, [], session_ids=["unknown"])
    assert unavailable.body.session_logs[0].availability == "not_supplied"
    assert unavailable.body.session_logs[0].entries == ()
    empty = build_snapshot(
        run, artifacts, [], session_logs=SessionLogStore(store.db_path), session_ids=["unknown"]
    )
    assert empty.body.session_logs[0].availability == "empty"
    assert empty.body.session_logs[0].entries == ()


def test_generated_time_normalizes_aware_offsets_and_rejects_naive_time(tmp_path: Path) -> None:
    store = ResearchStore(tmp_path / "source.sqlite3")
    run = store.create_run("r", "BTC-USDT-PERP", "4h", AS_OF)
    artifacts = ArtifactStore(store.db_path, tmp_path / "originals")
    offset = GENERATED_AT.astimezone(timezone(timedelta(hours=8)))
    snapshot = build_snapshot(run, artifacts, [], clock=lambda: offset)
    assert snapshot.body.generated_at.tzinfo is UTC
    with pytest.raises(CoreError):
        build_snapshot(run, artifacts, [], clock=lambda: GENERATED_AT.replace(tzinfo=None))


def test_large_checkpoint_json_and_price_string_survive_exactly(tmp_path: Path) -> None:
    store = ResearchStore(tmp_path / "source.sqlite3")
    run = store.create_run("r", "BTC-USDT-PERP", "4h", AS_OF)
    run = store.transition(
        "r",
        ResearchStage.PREPARE,
        {
            "price": "10000000000000000000000000000.0000000000000001",
            "text": "合成证据" * 100_000,
        },
        run.version,
    )
    snapshot = build_snapshot(run, ArtifactStore(store.db_path, tmp_path / "originals"), [])
    path = tmp_path / "large.json"
    write_snapshot(snapshot, path)
    assert load_snapshot(path).body.run.checkpoint == run.checkpoint
    assert (
        json.loads(path.read_text(encoding="utf-8"))["body"]["capture_kind"] == "research_snapshot"
    )
