"""Source-owned event titles identify issuers and estimates without splitting families."""

import json
import os
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml

from packages.kernel.decision_hub_kernel.application.perpetual_macro_context import (
    freeze_macro_context,
    verify_macro_context,
)
from packages.kernel.decision_hub_kernel.application.positioning_event_cards import event_dashboard
from packages.kernel.decision_hub_kernel.application.positioning_event_catalog import load_catalog
from packages.kernel.decision_hub_kernel.ports.market_path import canonical_hash

AT = datetime(2026, 11, 6, tzinfo=UTC)


def stage(family: str = "mega_earnings", **changes: Any) -> dict[str, Any]:
    return dict(event_key=f"{family}:source-stage", family=family, phase="earnings_release",
                time_precision="date", scheduled_at=None, scheduled_date="2026-11-17",
                source_timezone="America/Los_Angeles", jurisdiction="US-AAPL",
                known_at=(AT - timedelta(days=1)).isoformat(), source_url="https://example.org/",
                gaps=["phase_measurement_unavailable"]) | changes


def dashboard(events: list[dict[str, Any]]) -> dict[str, Any]:
    return event_dashboard(load_catalog(), {"events": events}, AT, coverage_manifest={})


def reseal(body: dict[str, Any]) -> dict[str, Any]:
    body["material_sha256"] = canonical_hash(
        {key: value for key, value in body.items() if key != "material_sha256"}
    )
    return body


@pytest.fixture
def files(tmp_path: Path) -> tuple[Path, Path]:
    catalog = tmp_path / "catalog.yaml"
    catalog.write_text(yaml.safe_dump({"schema_version": "event-catalog.v1", "catalog": [
        row.model_dump() for row in load_catalog() if row.family in ("mega_earnings", "gdp")
    ]}), encoding="utf-8")
    clock = (AT - timedelta(days=1)).timestamp()
    os.utime(catalog, (clock, clock))
    events = tmp_path / "events.json"
    events.write_text(json.dumps({"events": [stage()]}), encoding="utf-8")
    return catalog, events


def freeze(files: tuple[Path, Path], events: list[dict[str, Any]]) -> dict[str, Any]:
    catalog, path = files
    path.write_text(json.dumps({"events": events}), encoding="utf-8")
    return freeze_macro_context(AT, macro_root=path.parent / "absent",
                                catalog_path=catalog, events_path=path)


@pytest.mark.parametrize("family,title", [
    ("mega_earnings", "苹果（AAPL）财报"),
    ("mega_earnings", "亚马逊（AMZN）财报"),
    ("gdp", "美国 GDP（第二次估计）"),
])
def test_source_title_overrides_only_card_title_without_changing_identity_or_statistics(
    family: str, title: str,
) -> None:
    original = stage(family)
    baseline = dashboard([original])
    material = original | {"event_title": title}
    before = deepcopy(material)
    projected = dashboard([material])
    assert projected["events"][0]["title"] == title
    assert projected["events"][0] == baseline["events"][0] | {"title": title}
    assert projected["catalog"] == baseline["catalog"]
    assert material == before


def test_absent_title_uses_exact_legacy_catalog_title() -> None:
    entry = next(row for row in load_catalog() if row.family == "mega_earnings")
    event = dashboard([stage()])["events"][0]
    assert event["title"] == entry.title
    assert "event_title" not in event


@pytest.mark.parametrize("title", [None, 0, True, [], {}, "", " \t ", "x" * 161,
                                      "a\nb", "a\rb", "a\tb", "a\x00b", "a\x7fb",
                                      "a\x85b", "a\u2028b", "a\u2029b", "a\u202eb"])
def test_invalid_source_title_fails_closed(title: Any) -> None:
    with pytest.raises(ValueError):
        dashboard([stage(event_title=title)])


def test_title_bound_is_inclusive_and_valid_source_text_is_preserved() -> None:
    title = "财" * 160
    assert dashboard([stage(event_title=title)])["events"][0]["title"] == title
    assert dashboard([stage(event_title=" 苹果 AAPL ")])["events"][0]["title"] == " 苹果 AAPL "


def test_frozen_calendar_keeps_sparse_issuer_and_gdp_estimate_titles(
    files: tuple[Path, Path],
) -> None:
    events = [stage(event_title="苹果（AAPL）财报"),
              stage(event_key="mega_earnings:amazon", event_title="亚马逊（AMZN）财报"),
              stage("gdp", phase=None, event_title="美国 GDP（第二次估计）"),
              stage(event_key="mega_earnings:legacy")]
    result = freeze(files, events)
    assert result["event_catalog"].get("event_titles") == {
        "mega_earnings:source-stage": "苹果（AAPL）财报",
        "mega_earnings:amazon": "亚马逊（AMZN）财报",
        "gdp:source-stage": "美国 GDP（第二次估计）",
    }
    verify_macro_context(result, AT)
    changed = deepcopy(result)
    changed["event_catalog"]["event_titles"]["mega_earnings:amazon"] = "错误公司"
    with pytest.raises(ValueError):
        verify_macro_context(changed, AT)


def test_generic_title_does_not_extend_legacy_calendar_shape(files: tuple[Path, Path]) -> None:
    original = stage()
    title = next(row for row in load_catalog() if row.family == "mega_earnings").title
    legacy = freeze(files, [original])["event_catalog"]
    explicit = freeze(files, [original | {"event_title": title}])["event_catalog"]
    assert "event_titles" not in legacy
    assert json.dumps(legacy) == json.dumps(explicit)


@pytest.mark.parametrize("titles", [None, [], "Apple", {"absent:event": "苹果"},
    {1: "苹果"}, {"mega_earnings:source-stage": None},
    {"mega_earnings:source-stage": " "}, {"mega_earnings:source-stage": "x" * 161},
    {"mega_earnings:source-stage": "苹果\n亚马逊"},
    {"mega_earnings:source-stage": "苹果\u2028亚马逊"}])
def test_resealed_invalid_title_map_is_rejected(
    files: tuple[Path, Path], titles: Any,
) -> None:
    result = freeze(files, [stage()])
    result["event_catalog"]["event_titles"] = titles
    with pytest.raises(ValueError):
        verify_macro_context(reseal(result), AT)


@pytest.mark.parametrize("with_title", [False, True])
def test_frozen_context_verification_does_not_reread_sources(
    files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, with_title: bool,
) -> None:
    event = stage(event_title="苹果（AAPL）财报") if with_title else stage()
    result = freeze(files, [event])
    before = deepcopy(result)
    for path in files:
        path.unlink()

    def forbidden_read(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("frozen context must not reread source files")

    monkeypatch.setattr(Path, "read_bytes", forbidden_read)
    monkeypatch.setattr(Path, "read_text", forbidden_read)
    verify_macro_context(result, AT)
    assert result == before


def test_invalid_title_material_is_reported_as_explicit_freeze_gap(
    files: tuple[Path, Path],
) -> None:
    result = freeze(files, [stage(event_title="苹果\n亚马逊")])
    assert result["event_catalog"]["events"] == []
    assert "event_material_invalid:ValueError" in result["event_gaps"]
    verify_macro_context(result, AT)
