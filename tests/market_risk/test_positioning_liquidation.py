from __future__ import annotations

import hashlib
import importlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from packages.kernel.decision_hub_kernel.ports.positioning import PositioningSnapshotV1
from packages.provider_adapters.research.raw_capture import RawBodyArchive

NOW = datetime(2026, 11, 2, 12, tzinfo=UTC)


def api() -> Any:
    try:
        return importlib.import_module(
            "packages.kernel.decision_hub_kernel.application.positioning_liquidation"
        )
    except ModuleNotFoundError:
        pytest.fail("T6 durable independent-hour liquidation reference accumulator is missing")


def sample(
    archive: RawBodyArchive,
    at: datetime,
    *,
    long: int = 100,
    short: int = 20,
    symbol: str = "BTCUSDT",
    status: str = "ok",
    coverage_seconds: int = 3600,
    identity: str = "",
) -> list[PositioningSnapshotV1]:
    raw = json.dumps(
        dict(
            explicit_test_fixture=True, at=at.isoformat(), long=long, short=short, identity=identity
        )
    ).encode()
    digest, _ = archive.put(raw)
    return [
        PositioningSnapshotV1.model_validate(
            dict(
                symbol=symbol,
                venue="okx",
                metric=name,
                status=status,
                value=str(value),
                unit="USDT",
                period_end=at,
                fetched_at=at,
                source_url="https://example.test/explicit-liquidation-fixture",
                raw_sha256=digest,
                coverage_start=at - timedelta(seconds=coverage_seconds),
                coverage_end=at,
            )
        )
        for name, value in [("liq_long_1h", long), ("liq_short_1h", short)]
    ]


def accumulator(tmp_path: Path) -> tuple[Any, RawBodyArchive]:
    archive = RawBodyArchive(tmp_path / "raw")
    return api().PositioningLiquidationAccumulator(tmp_path / "state", raw_archive=archive), archive


def fill(
    acc: Any, archive: RawBodyArchive, *, hours: int = 168, oldest: datetime | None = None
) -> None:
    start = oldest if oldest is not None else NOW - timedelta(hours=hours)
    for i in range(hours):
        at = start + timedelta(hours=i)
        acc.observe("BTCUSDT", sample(archive, at, long=i + 1), as_of=at)


def test_partial_current_and_missing_hours_stay_unknown_without_zero_fill(tmp_path: Path) -> None:
    acc, archive = accumulator(tmp_path)
    result = acc.observe("BTCUSDT", sample(archive, NOW, status="partial"), as_of=NOW)
    assert result["risk"] == dict(
        liquidation_complete=False,
        liquidation_reference_hours=0,
        liquidation_long_1h=100.0,
        liquidation_short_1h=20.0,
        liquidation_percentile99=None,
    )
    assert result["reference"]["status"] == "unknown"
    assert result["reference"]["partial_hours"] == 1
    assert result["reference"]["observed_hours"] == 1
    assert result["gaps"]
    result = acc.observe("BTCUSDT", [], as_of=NOW + timedelta(hours=2))
    assert result["risk"]["liquidation_long_1h"] is None
    assert result["risk"]["liquidation_short_1h"] is None
    assert result["reference"]["gap_hours"] == 2
    assert result["risk"]["liquidation_reference_hours"] == 0


def test_167_complete_hours_are_insufficient_and_current_hour_is_excluded(tmp_path: Path) -> None:
    acc, archive = accumulator(tmp_path)
    fill(acc, archive, hours=167)
    result = acc.observe("BTCUSDT", sample(archive, NOW, long=99999), as_of=NOW)
    assert result["risk"]["liquidation_complete"] is True
    assert result["risk"]["liquidation_reference_hours"] == 167
    assert result["risk"]["liquidation_percentile99"] is None
    assert result["reference"]["status"] == "unknown"


def test_168_hours_nearest_rank99_excludes_current_and_survives_restart(tmp_path: Path) -> None:
    acc, archive = accumulator(tmp_path)
    fill(acc, archive)
    rows = sample(archive, NOW, long=99999)
    result = acc.observe("BTCUSDT", rows, as_of=NOW)
    assert result["risk"]["liquidation_reference_hours"] == 168
    assert result["risk"]["liquidation_percentile99"] == 167.0
    assert result["reference"]["status"] == "ready"
    restarted = api().PositioningLiquidationAccumulator(tmp_path / "state", raw_archive=archive)
    before = result["reference"]["state_sha256"]
    repeated = restarted.observe("BTCUSDT", rows, as_of=NOW + timedelta(seconds=1))
    assert repeated["reference"]["state_sha256"] == before
    assert repeated["risk"] == result["risk"]
    original = Path(result["reference"]["observation_ref"])
    assert (
        hashlib.sha256(original.read_bytes()).hexdigest()
        == result["reference"]["observation_sha256"]
    )


def test_twelve_overlapping_polls_in_one_hour_are_one_reference_hour(tmp_path: Path) -> None:
    acc, archive = accumulator(tmp_path)
    for minute in range(0, 60, 5):
        at = NOW + timedelta(minutes=minute)
        acc.observe("BTCUSDT", sample(archive, at, long=minute + 1), as_of=at)
    result = acc.observe("BTCUSDT", [], as_of=NOW + timedelta(hours=1))
    assert result["risk"]["liquidation_reference_hours"] == 1
    assert result["reference"]["observed_hours"] == 2
    assert result["risk"]["liquidation_percentile99"] is None


def test_overlapping_windows_across_neighboring_hour_buckets_do_not_add_weight(
    tmp_path: Path,
) -> None:
    acc, archive = accumulator(tmp_path)
    first = NOW + timedelta(minutes=55)
    acc.observe("BTCUSDT", sample(archive, first), as_of=first)
    overlap = NOW + timedelta(hours=1, minutes=5)
    acc.observe("BTCUSDT", sample(archive, overlap), as_of=overlap)
    later = NOW + timedelta(hours=1, minutes=55)
    accepted = acc.observe("BTCUSDT", sample(archive, later), as_of=later)
    assert accepted["risk"]["liquidation_complete"] is True
    query = acc.observe("BTCUSDT", [], as_of=NOW + timedelta(hours=2))
    assert query["risk"]["liquidation_reference_hours"] == 2


def test_partial_can_upgrade_but_only_real_complete_coverage_counts(tmp_path: Path) -> None:
    acc, archive = accumulator(tmp_path)
    acc.observe("BTCUSDT", sample(archive, NOW, status="partial"), as_of=NOW)
    short = NOW + timedelta(minutes=5)
    result = acc.observe("BTCUSDT", sample(archive, short, coverage_seconds=3599), as_of=short)
    assert result["risk"]["liquidation_complete"] is False
    full = NOW + timedelta(minutes=10)
    acc.observe("BTCUSDT", sample(archive, full), as_of=full)
    query = acc.observe("BTCUSDT", [], as_of=NOW + timedelta(hours=1))
    assert query["risk"]["liquidation_reference_hours"] == 1


def test_30day_window_discards_old_complete_hours_and_separates_assets(tmp_path: Path) -> None:
    acc, archive = accumulator(tmp_path)
    fill(acc, archive, hours=168, oldest=NOW - timedelta(days=38))
    result = acc.observe("BTCUSDT", sample(archive, NOW), as_of=NOW)
    assert result["risk"]["liquidation_reference_hours"] == 0
    assert result["risk"]["liquidation_percentile99"] is None
    eth = acc.observe("ETHUSDT", sample(archive, NOW, symbol="ETHUSDT"), as_of=NOW)
    assert eth["risk"]["liquidation_reference_hours"] == 0


@pytest.mark.parametrize("field", ["fetched_at", "period_end", "coverage_end"])
def test_future_sources_are_rejected_before_state_write(tmp_path: Path, field: str) -> None:
    acc, archive = accumulator(tmp_path)
    rows = sample(archive, NOW)
    rows[0] = rows[0].model_copy(update={field: NOW + timedelta(seconds=1)})
    with pytest.raises(ValueError, match="future"):
        acc.observe("BTCUSDT", rows, as_of=NOW)
    assert not (tmp_path / "state" / "BTCUSDT" / "latest.json").exists()


def test_raw_original_and_state_hash_tamper_fail_closed(tmp_path: Path) -> None:
    acc, archive = accumulator(tmp_path)
    rows = sample(archive, NOW)
    result = acc.observe("BTCUSDT", rows, as_of=NOW)
    state_pointer = tmp_path / "state" / "BTCUSDT" / "latest.json"
    pointer = json.loads(state_pointer.read_text(encoding="utf-8"))
    target = state_pointer.parent / pointer["file"]
    target.write_bytes(target.read_bytes() + b" ")
    with pytest.raises(ValueError, match="sha256"):
        api().PositioningLiquidationAccumulator(tmp_path / "state", raw_archive=archive).observe(
            "BTCUSDT", rows, as_of=NOW
        )
    digest = rows[0].raw_sha256
    assert digest is not None
    (archive.root / digest[:2] / digest).write_bytes(b"tampered")
    clean = api().PositioningLiquidationAccumulator(tmp_path / "new-state", raw_archive=archive)
    with pytest.raises(ValueError, match="corrupt"):
        clean.observe("BTCUSDT", rows, as_of=NOW)
    assert result["reference"]["observation_sha256"]


def test_reference_original_tamper_and_symbol_mismatch_reject(tmp_path: Path) -> None:
    acc, archive = accumulator(tmp_path)
    prior = NOW - timedelta(hours=1)
    result = acc.observe("BTCUSDT", sample(archive, prior), as_of=prior)
    Path(result["reference"]["observation_ref"]).write_bytes(b"changed")
    with pytest.raises(ValueError, match="sha256"):
        acc.observe("BTCUSDT", [], as_of=NOW)
    with pytest.raises(ValueError, match="symbol"):
        acc.observe("ETHUSDT", sample(archive, NOW), as_of=NOW)


def test_current_partial_remains_incomplete_even_after_168_complete_hours(tmp_path: Path) -> None:
    acc, archive = accumulator(tmp_path)
    fill(acc, archive)
    result = acc.observe("BTCUSDT", sample(archive, NOW, status="partial"), as_of=NOW)
    assert result["risk"]["liquidation_reference_hours"] == 168
    assert result["risk"]["liquidation_complete"] is False
    assert result["reference"]["status"] == "unknown"
    assert result["risk"]["liquidation_long_1h"] == 100


def test_actual_zero_reference_does_not_invent_positive_threshold(tmp_path: Path) -> None:
    acc, archive = accumulator(tmp_path)
    for i in range(168):
        at = NOW - timedelta(hours=168 - i)
        acc.observe("BTCUSDT", sample(archive, at, long=0, short=0), as_of=at)
    result = acc.observe("BTCUSDT", sample(archive, NOW, long=0, short=0), as_of=NOW)
    assert result["risk"]["liquidation_percentile99"] is None
    assert result["risk"]["liquidation_long_1h"] == 0
    assert result["reference"]["status"] == "unknown"


def test_pair_missing_and_mismatched_windows_are_incomplete(tmp_path: Path) -> None:
    acc, archive = accumulator(tmp_path)
    rows = sample(archive, NOW)
    result = acc.observe("BTCUSDT", rows[:1], as_of=NOW)
    assert result["risk"]["liquidation_complete"] is False
    rows[1] = rows[1].model_copy(update={"coverage_start": NOW - timedelta(minutes=30)})
    result = acc.observe("BTCUSDT", rows, as_of=NOW)
    assert result["risk"]["liquidation_complete"] is False
    assert result["gaps"]


def test_naive_query_and_duplicate_side_reject(tmp_path: Path) -> None:
    acc, archive = accumulator(tmp_path)
    with pytest.raises(ValueError, match="timezone"):
        acc.observe("BTCUSDT", [], as_of=NOW.replace(tzinfo=None))
    rows = sample(archive, NOW)
    with pytest.raises(ValueError, match="duplicate"):
        acc.observe("BTCUSDT", [*rows, rows[0]], as_of=NOW)


def test_query_before_saved_observation_is_rejected_without_mutation(tmp_path: Path) -> None:
    acc, archive = accumulator(tmp_path)
    acc.observe("BTCUSDT", sample(archive, NOW), as_of=NOW)
    before = (tmp_path / "state" / "BTCUSDT" / "latest.json").read_bytes()
    with pytest.raises(ValueError, match="future_state"):
        acc.observe("BTCUSDT", [], as_of=NOW - timedelta(hours=1))
    assert (tmp_path / "state" / "BTCUSDT" / "latest.json").read_bytes() == before


def test_reference_window_overlapping_current_is_excluded(tmp_path: Path) -> None:
    acc, archive = accumulator(tmp_path)
    earlier = NOW - timedelta(minutes=10)
    acc.observe("BTCUSDT", sample(archive, earlier), as_of=earlier)
    result = acc.observe("BTCUSDT", sample(archive, NOW), as_of=NOW)
    assert result["risk"]["liquidation_complete"] is True
    assert result["risk"]["liquidation_reference_hours"] == 0
