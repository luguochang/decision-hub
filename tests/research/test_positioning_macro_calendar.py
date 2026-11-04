"""New calendar precision survives freezing; existing frozen v1 bodies stay readable."""

import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest
import yaml

from packages.kernel.decision_hub_kernel.application.perpetual_macro_context import (
    freeze_macro_context,
    verify_macro_context,
)
from packages.kernel.decision_hub_kernel.application.positioning_event_catalog import load_catalog
from packages.kernel.decision_hub_kernel.ports.market_path import canonical_hash

AT = datetime(2026, 11, 6, tzinfo=UTC)


def sealed(body):
    body["material_sha256"] = canonical_hash(
        {key: value for key, value in body.items() if key != "material_sha256"}
    )
    return body


def test_freeze_preserves_date_window_jurisdiction_and_independent_coverage(tmp_path):
    catalog = tmp_path / "catalog.yaml"
    catalog.write_text(
        yaml.safe_dump(
            {
                "schema_version": "event-catalog.v1",
                "catalog": [(load_catalog()[0].model_dump() | {"family": "us_federal_election"})],
            }
        ),
        encoding="utf-8",
    )
    common = dict(
        family="us_federal_election",
        known_at=(AT - timedelta(days=1)).isoformat(),
        source_url="https://www.fec.gov/",
        scheduled_at=None,
    )
    events = [
        common
        | dict(
            event_key="vote:US",
            phase="voting",
            scheduled_date="2026-11-03",
            time_precision="date",
            source_timezone=None,
            jurisdiction="US",
        ),
        common
        | dict(
            event_key="count:CA",
            phase="count_reporting",
            scheduled_date=None,
            time_precision="window",
            source_timezone="America/Los_Angeles",
            jurisdiction="US-CA",
            window_start_at="2026-11-04T04:00:00+00:00",
            window_end_at=None,
        ),
    ]
    path = tmp_path / "material.json"
    path.write_text(json.dumps({"events": events}), encoding="utf-8")
    result = freeze_macro_context(
        AT, macro_root=tmp_path / "absent", catalog_path=catalog, events_path=path
    )
    calendar = result["event_catalog"]
    rows = [dict(zip(calendar["events_columns"], row, strict=True)) for row in calendar["events"]]
    assert rows[0]["scheduled_date"] == "2026-11-03"
    assert rows[0]["jurisdiction"] == "US" and rows[0]["scheduled_at"] is None
    assert rows[1]["window_end_at"] is None and rows[1]["jurisdiction"] == "US-CA"
    assert "coverage_audit" in calendar
    verify_macro_context(result, AT)
    path.write_text("changed later", encoding="utf-8")
    verify_macro_context(result, AT)
    broken = deepcopy(result)
    broken["event_catalog"]["coverage_audit"]["manifest_as_of"] = (
        AT + timedelta(seconds=1)
    ).isoformat()
    with pytest.raises(ValueError):
        verify_macro_context(sealed(broken), AT)
    broken = deepcopy(result)
    index = broken["event_catalog"]["events_columns"].index("window_end_at")
    broken["event_catalog"]["events"][1][index] = "2026-11-03T00:00:00+00:00"
    with pytest.raises(ValueError):
        verify_macro_context(sealed(broken), AT)
    # A historical compact v1 body has neither timing extension columns nor coverage audit.
    legacy = deepcopy(result)
    retained = [
        "event_key",
        "family",
        "phase",
        "scheduled_at",
        "known_at_index",
        "source_url_index",
        "guidance_index",
        "gaps",
    ]
    legacy["event_catalog"]["events"] = []
    legacy["event_catalog"]["events_columns"] = retained
    legacy["event_catalog"].pop("coverage_audit")
    verify_macro_context(sealed(legacy), AT)
