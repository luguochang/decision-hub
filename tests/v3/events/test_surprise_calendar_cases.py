"""另外两族的临时官方形状日历链；全部时钟与数据均明确合成。"""

from datetime import datetime, timedelta
from pathlib import Path

import pytest

from packages.core_v3.events.storage import EventStore
from packages.core_v3.feature_store.consensus_models import MetricSpec, canonical
from packages.core_v3.feature_store.consensus_parser import parse_consensus_row
from packages.core_v3.feature_store.release_models import MetricIdentity, MetricMapping
from packages.core_v3.feature_store.storage import Feature, FeatureStore
from packages.core_v3.forecast.event_scenario_models import ScenarioPolicy
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.event_assessment import assess_event, load_assessment
from packages.core_v3.research.event_freeze import EventInputFreezer, archive_configuration
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.state_machine import ResearchStore
from tests.v3.events.test_events_support import ingest
from tests.v3.events.test_surprise_support import AT, CUTOFF, context, inputs
from tests.v3.feature_store.test_calendar_support import FED_HTML, source
from tests.v3.feature_store.test_consensus_support import RAW


def mapping_for(artifacts: ArtifactStore, events: EventStore, family: str):
    if family == "FOMC":
        ingest(artifacts, events, source(artifacts), AT + timedelta(minutes=1), FED_HTML)
    views = [events.read_as_of(i, CUTOFF) for i in events.event_ids()]
    view = next(
        v
        for v in views
        if v is not None
        and v.schedule.binding.family == family
        and v.schedule.binding.phase != "press_conference"
    )
    metric_id = "us.fomc.target_upper" if family == "FOMC" else "us.pce.core.mom"
    evidence = artifacts.put(
        ("SYNTHETIC " + family + " exact mapping").encode(),
        source_id="synthetic-definition",
        source_uri="https://example.org/synthetic-definition",
        known_at=AT,
        media_type="text/plain",
    )
    metric = MetricSpec.model_validate(
        {
            "metric_id": metric_id,
            "family": family,
            "country": "United States",
            "ticker": "SYNTHETIC-" + family,
            "category": "Synthetic " + family,
            "event": "Synthetic " + family,
            "unit": "%",
        }
    )
    identity = MetricIdentity.model_validate(
        {
            "metric_id": metric_id,
            "family": family,
            "release_id": view.schedule.event_id,
            "reference_period": "2026-10" if family == "FOMC" else "2026-09",
            "seasonal_adjustment": "not_applicable" if family == "FOMC" else "SA",
            "statistical_basis": "target_rate" if family == "FOMC" else "core_mom",
            "phase": "decision" if family == "FOMC" else "initial",
            "unit": "%",
            "rate_basis": "target_upper" if family == "FOMC" else "not_applicable",
        }
    )
    mapping = MetricMapping(
        mapping_id="synthetic-" + family,
        configured_at=AT,
        identity=identity,
        provider_event_id="synthetic-" + family,
        provider_reference="Oct" if family == "FOMC" else "Sep",
        provider_reference_date="2026-10-31T00:00:00"
        if family == "FOMC"
        else "2026-09-30T00:00:00",
        metric=metric,
        supporting_observation_ids=(evidence.observation_id,),
    )
    assert view.schedule.scheduled_at is not None
    return mapping, view.schedule.scheduled_at


def record(
    features: FeatureStore,
    artifacts: ArtifactStore,
    mapping: MetricMapping,
    scheduled: datetime,
    received: datetime,
    actual: str,
) -> None:
    row = {
        **RAW,
        "CalendarId": mapping.provider_event_id,
        "Ticker": mapping.metric.ticker,
        "Category": mapping.metric.category,
        "Event": mapping.metric.event,
        "Date": scheduled.isoformat(),
        "Reference": mapping.provider_reference,
        "ReferenceDate": mapping.provider_reference_date,
        "Actual": actual,
        "Forecast": "2.0%",
    }
    uri = "https://api.tradingeconomics.com/calendar/country/united%20states/2026-10-01/2026-10-31"
    item = parse_consensus_row(
        row,
        mapping.metric,
        known_at=received,
        source_uri=uri,
        artifact_observation_id="0" * 64,
        row_index=0,
    )
    raw = artifacts.put(
        canonical([row]),
        source_id=item.source_id,
        source_uri=uri,
        known_at=received,
        media_type="application/json",
    )
    item = parse_consensus_row(
        row,
        mapping.metric,
        known_at=received,
        source_uri=uri,
        artifact_observation_id=raw.observation_id,
        row_index=0,
    )
    features.write_features(
        [
            Feature(
                "economic_consensus",
                "MACRO:US",
                received,
                item.model_dump(mode="json"),
                item.source_id,
            )
        ]
    )


@pytest.mark.parametrize("family", ["PCE", "FOMC"])
def test_official_shape_calendar_to_pre_freeze_new_actual_and_detached_reload(
    tmp_path: Path, family: str
) -> None:
    features, artifacts, events, _, _, _ = inputs(tmp_path)
    mapping, scheduled = mapping_for(artifacts, events, family)
    policy = ScenarioPolicy(
        policy_id="synthetic-zero",
        version=1,
        configured_at=AT,
        required_metric_ids=(mapping.metric.metric_id,),
    )
    record(features, artifacts, mapping, scheduled, AT + timedelta(hours=1), "")
    p = archive_configuration(policy, artifacts, clock=lambda: AT)
    m = archive_configuration(mapping, artifacts, clock=lambda: AT)
    owner = context(artifacts.db_path)
    freezer = EventInputFreezer(
        features,
        artifacts,
        events,
        ExecutionStore(ResearchStore(artifacts.db_path)),
        clock=lambda: CUTOFF,
    )
    pre = freezer.freeze_pre_event(
        owner, event_id=mapping.identity.release_id, policy_ref=p, mapping_refs=(m,)
    )
    received = scheduled + timedelta(seconds=20)
    record(features, artifacts, mapping, scheduled, received, "2.3%")
    post = context(artifacts.db_path, received + timedelta(seconds=1), "synthetic-post")
    freezer.clock = lambda: received + timedelta(seconds=2)
    actual = freezer.freeze_actual(post, pre)
    result = assess_event(pre, actual, artifacts, features, clock=freezer.clock)
    features.close()
    loaded = load_assessment(result, ArtifactStore(artifacts.db_path, artifacts.directory))
    assert (
        loaded.comparison.status == "complete" and loaded.comparison.metrics[0].difference == "0.3"
    )
    assert loaded.comparison.metrics[0].z_score is None and loaded.within_five_minutes is None
