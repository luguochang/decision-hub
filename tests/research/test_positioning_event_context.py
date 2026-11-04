import hashlib
import json
from datetime import UTC, datetime, timedelta
from importlib import import_module

import pytest

from packages.kernel.decision_hub_kernel.application.positioning_runtime import (
    PositioningRuntimeStore,
)

AT = datetime(2026, 11, 1, 16, tzinfo=UTC)
MODULE = "packages.kernel.decision_hub_kernel.application."


def saved(store, at=AT):
    store.save(
        [
            dict(
                symbol="BTCUSDT",
                as_of=at.isoformat(),
                crowding={"long": 0.9, "short": 0.2},
                metrics=[
                    dict(
                        venue="deribit",
                        metric="dvol",
                        status="ok",
                        value="53.2",
                        period_end=at.isoformat(),
                        fetched_at=at.isoformat(),
                        source_url="https://www.deribit.com/api/v2/public/get_volatility_index_data",
                    )
                ],
            )
        ],
        as_of=at,
    )


def test_event_context_keeps_current_observation_distinct_and_read_only(tmp_path):
    store = PositioningRuntimeStore(tmp_path)
    saved(store)
    dashboard = {"events": [{"event_key": "fixture", "dvol": None, "crowding": None}]}
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    result = import_module(MODULE + "positioning_event_context").attach_event_market_context(
        dashboard, store, as_of=AT
    )
    current = result["events"][0]["market_context"]
    assert current["status"] == "available"
    assert current["symbol"] == "BTCUSDT"
    assert current["dvol"] == 53.2
    assert current["crowding"] == {"long": 0.9, "short": 0.2}
    assert current["as_of"] == AT.isoformat()
    assert dashboard["events"][0].get("market_context") is None
    assert result["events"][0]["dvol"] is None
    assert before == {p.name: p.read_bytes() for p in tmp_path.iterdir()}


@pytest.mark.parametrize(
    "delta,status", [(timedelta(minutes=16), "stale"), (-timedelta(seconds=1), "unavailable")]
)
def test_stale_or_future_context_never_supplies_current_values(tmp_path, delta, status):
    store = PositioningRuntimeStore(tmp_path)
    saved(store)
    result = import_module(MODULE + "positioning_event_context").attach_event_market_context(
        {"events": [{}]}, store, as_of=AT + delta
    )
    current = result["events"][0]["market_context"]
    assert current["status"] == status
    assert current["dvol"] is None
    assert current["crowding"] == {"long": None, "short": None}
    assert current["gaps"]


def test_invalid_saved_snapshot_leaves_calendar_readable_with_explicit_gap(tmp_path):
    (tmp_path / "latest.json").write_text("{broken")
    value = import_module(MODULE + "positioning_event_context").attach_event_market_context(
        {"events": [{"event_key": "preserved"}]}, PositioningRuntimeStore(tmp_path), as_of=AT
    )
    assert value["events"][0]["event_key"] == "preserved"
    assert value["events"][0]["market_context"]["status"] == "unavailable"


def test_default_material_index_checks_identity_and_never_writes(tmp_path, monkeypatch):
    monkeypatch.delenv("DECISION_HUB_POSITIONING_EVENTS", raising=False)
    body = tmp_path / "body.json"
    body.write_text('{"events": []}')
    index = tmp_path / "index.json"
    index.write_text(
        json.dumps(
            {
                "schema_version": "positioning-event-index.v1",
                "path": str(body),
                "sha256": hashlib.sha256(body.read_bytes()).hexdigest(),
            }
        )
    )
    module = import_module(MODULE + "positioning_event_material")
    assert module.read_event_material(index_path=index) == ({"events": []}, body)
    body.write_text('{"events": [1]}')
    with pytest.raises(ValueError, match="sha256"):
        module.read_event_material(index_path=index)


def test_missing_default_index_is_explicitly_empty_without_creation(tmp_path, monkeypatch):
    monkeypatch.delenv("DECISION_HUB_POSITIONING_EVENTS", raising=False)
    index = tmp_path / "absent.json"
    assert import_module(MODULE + "positioning_event_material").read_event_material(
        index_path=index
    ) == ({}, None)
    assert not index.exists()


def test_pinned_independent_coverage_hash_is_verified_without_writes(tmp_path):
    import yaml

    path = tmp_path / "coverage.yaml"
    path.write_text(yaml.safe_dump({"schema_version": "event-coverage.v1"}), encoding="utf-8")
    material = {"coverage_manifest": {"path": str(path),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}}
    read = import_module(MODULE + "positioning_event_material").read_event_coverage_manifest
    before = path.read_bytes()
    assert read(material)["schema_version"] == "event-coverage.v1"
    assert path.read_bytes() == before
    path.write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="coverage_sha256"):
        read(material)
