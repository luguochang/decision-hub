"""日历只有原文支持的身份、当地时刻和明确版本时区才可归一化。"""

import hashlib
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.feature_store.calendar_parser import parse_calendar
from packages.core_v3.feature_store.calendar_sources import (
    local_to_utc,
    pinned_zone,
    verify_timezone_policy,
)
from packages.core_v3.research.artifacts import ArtifactStore
from tests.v3.feature_store.test_calendar_support import BEA_HTML, FED_HTML, source, tzif


def test_physical_releases_and_bound_metrics_remain_distinct(tmp_path: Path) -> None:
    artifacts = ArtifactStore(tmp_path / "a.db", tmp_path / "raw")
    fed = parse_calendar(FED_HTML, source(artifacts), tzif())
    bea = parse_calendar(BEA_HTML, source(artifacts, "BEA"), tzif())
    assert [v.schedule.scheduled_at for v in fed] == [
        datetime(2026, 10, 28, 18, tzinfo=UTC),
        datetime(2026, 10, 28, 18, 30, tzinfo=UTC),
    ]
    assert [v.schedule.binding.phase for v in fed] == ["decision", "press_conference"]
    assert [v.schedule.scheduled_at for v in bea] == [
        datetime(2026, 10, 29, 12, 30, tzinfo=UTC)
    ] * 2
    assert len({v.schedule.event_id for v in (*fed, *bea)}) == 4
    assert len(bea[1].schedule.binding.metric_ids) == 4
    assert bea[0].schedule.binding.release_stage == "advance"


@pytest.mark.parametrize(
    "wall,want",
    [
        ("2026-10-28T14:00:00", "2026-10-28T18:00:00+00:00"),
        ("2026-11-06T08:30:00", "2026-11-06T13:30:00+00:00"),
    ],
)
def test_pinned_summer_winter_rules(tmp_path: Path, wall: str, want: str) -> None:
    artifacts = ArtifactStore(tmp_path / "a.db", tmp_path / "raw")
    zone = pinned_zone(source(artifacts).timezone_policy, tzif())
    assert local_to_utc(datetime.fromisoformat(wall), zone).isoformat() == want


@pytest.mark.parametrize("wall", ["2026-03-08T02:30:00", "2026-11-01T01:30:00"])
def test_nonexistent_or_ambiguous_local_clock_fails(tmp_path: Path, wall: str) -> None:
    artifacts = ArtifactStore(tmp_path / "a.db", tmp_path / "raw")
    zone = pinned_zone(source(artifacts).timezone_policy, tzif())
    with pytest.raises(CoreError):
        local_to_utc(datetime.fromisoformat(wall), zone)


@pytest.mark.parametrize(
    "bad",
    [
        FED_HTML.replace(b"October 2026", b"October"),
        FED_HTML.replace(b"2:00 p.m.", b""),
        FED_HTML.replace(b"Two-day meeting, October 27 - 28", b"Other meeting"),
        FED_HTML.replace(b"FOMC Meeting", b"FOMC Minutes"),
        FED_HTML + FED_HTML,
        b"<html>challenge</html>",
    ],
)
def test_missing_or_ambiguous_structure_never_fills_defaults(tmp_path: Path, bad: bytes) -> None:
    artifacts = ArtifactStore(tmp_path / "a.db", tmp_path / "raw")
    with pytest.raises(CoreError):
        parse_calendar(bad, source(artifacts), tzif())


def test_timezone_database_and_shallow_source_damage_are_rejected(tmp_path: Path) -> None:
    artifacts = ArtifactStore(tmp_path / "a.db", tmp_path / "raw")
    spec = source(artifacts)
    with pytest.raises(CoreError):
        parse_calendar(FED_HTML, spec, b"damaged TZif")
    with pytest.raises(CoreError):
        parse_calendar(FED_HTML, spec.model_copy(update={"year": True}), tzif())


def test_actual_fed_h4_month_heading_is_supported(tmp_path: Path) -> None:
    artifacts = ArtifactStore(tmp_path / "a.db", tmp_path / "raw")
    content = FED_HTML.replace(b"<h2>", b"<h4>").replace(b"</h2>", b"</h4>")
    assert len(parse_calendar(content, source(artifacts), tzif())) == 2


def test_unrelated_incomplete_release_does_not_expand_declared_coverage(tmp_path: Path) -> None:
    artifacts = ArtifactStore(tmp_path / "a.db", tmp_path / "raw")
    unrelated = b"""<div class="row"><div class="col-xs-2"></div>
    <div class="col-xs-7"><p>Unbound unrelated event</p></div>
    <div class="col-xs-3"><p>TBD</p></div></div>"""
    assert len(parse_calendar(FED_HTML + unrelated, source(artifacts), tzif())) == 2


def test_actual_bea_apps_subdomain_can_prove_declared_timezone_policy(tmp_path: Path) -> None:
    artifacts = ArtifactStore(tmp_path / "a.db", tmp_path / "raw")
    spec = source(artifacts, "BEA")
    proof = artifacts.put(
        b"SYNTHETIC documented Eastern source clock.",
        source_id="synthetic:bea-clock",
        source_uri="https://apps.bea.gov/synthetic-policy",
        known_at=spec.timezone_policy.known_at,
        media_type="text/html",
    )
    changed = spec.timezone_policy.model_copy(
        update={"supporting_observation_ids": (proof.observation_id,)}
    )
    verify_timezone_policy(spec.model_copy(update={"timezone_policy": changed}), artifacts)


def test_explicit_cancelled_release_keeps_identity_without_filling_time(tmp_path: Path) -> None:
    artifacts = ArtifactStore(tmp_path / "a.db", tmp_path / "raw")
    spec = source(artifacts)
    old = parse_calendar(FED_HTML, spec, tzif())[0]
    changed = FED_HTML.replace(b"<p>FOMC Meeting</p>", b"<p>FOMC Meeting (Cancelled)</p>")
    changed = changed.replace(b"2:00 p.m.", b"")
    current = parse_calendar(changed, spec, tzif())[0]
    assert current.schedule.event_id == old.schedule.event_id
    assert current.schedule.status == "cancelled"
    assert current.schedule.scheduled_at is None and current.schedule.precision == "unknown"


def test_declared_new_york_version_cannot_substitute_another_valid_tzif(tmp_path: Path) -> None:
    artifacts = ArtifactStore(tmp_path / "a.db", tmp_path / "raw")
    spec = source(artifacts)
    utc_tzif = (Path(os.environ["PYTHONTZPATH"]) / "Etc" / "UTC").read_bytes()
    changed = spec.timezone_policy.model_copy(
        update={"tzif_sha256": hashlib.sha256(utc_tzif).hexdigest()}
    )
    with pytest.raises(CoreError):
        parse_calendar(FED_HTML, spec.model_copy(update={"timezone_policy": changed}), utc_tzif)
