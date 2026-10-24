"""真实临时存储中的合成 GDP 发布；不进行 HTTP 或历史回填。"""

from datetime import datetime, timedelta
from pathlib import Path

from packages.core_v3.events.storage import EventStore
from packages.core_v3.feature_store.consensus_models import (
    FEATURE_TYPE,
    MACRO_SYMBOL,
    MetricSpec,
    canonical,
)
from packages.core_v3.feature_store.consensus_parser import parse_consensus_row
from packages.core_v3.feature_store.release_models import MetricIdentity, MetricMapping
from packages.core_v3.feature_store.storage import Feature, FeatureStore
from packages.core_v3.forecast.event_scenario_models import ScenarioPolicy
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.state_machine import ResearchStage, ResearchStore
from tests.v3.events.test_events_support import ingest
from tests.v3.feature_store.test_calendar_support import AT, BEA_HTML, source
from tests.v3.feature_store.test_consensus_support import RAW

CUTOFF = AT + timedelta(days=1)
SCHEDULED = AT + timedelta(days=5, hours=12, minutes=30)
METRIC = MetricSpec(
    metric_id="us.gdp.qoq_annualized",
    family="GDP",
    country="United States",
    ticker="SYNTHETIC-GDP",
    category="GDP Growth Rate",
    event="GDP Growth Rate Advance",
    unit="%",
)


def inputs(root: Path):
    artifacts = ArtifactStore(root / "case.db", root / "raw")
    features = FeatureStore(root / "case.db")
    events = EventStore(root / "case.db", artifacts)
    spec = source(artifacts, "BEA")
    ingest(artifacts, events, spec, AT + timedelta(minutes=1), BEA_HTML)
    views = [events.read_as_of(i, CUTOFF) for i in events.event_ids()]
    event_id = next(
        v.schedule.event_id for v in views if v is not None and v.schedule.binding.family == "GDP"
    )
    evidence = artifacts.put(
        b"SYNTHETIC GDP SA real annualized quarter source mapping",
        source_id="synthetic-mapping",
        source_uri="https://example.org/synthetic-gdp-definition",
        known_at=AT,
        media_type="text/plain",
    )
    identity = MetricIdentity(
        metric_id=METRIC.metric_id,
        family="GDP",
        release_id=event_id,
        reference_period="2026-Q3",
        seasonal_adjustment="SA",
        statistical_basis="real_qoq_annualized",
        phase="advance",
        unit="%",
        rate_basis="not_applicable",
    )
    mapping = MetricMapping(
        mapping_id="synthetic-gdp",
        configured_at=AT,
        identity=identity,
        provider_event_id="synthetic-gdp-123",
        provider_reference="Q3",
        provider_reference_date="2026-09-30T00:00:00",
        metric=METRIC,
        supporting_observation_ids=(evidence.observation_id,),
    )
    policy = ScenarioPolicy(
        policy_id="synthetic-zero",
        version=1,
        configured_at=AT,
        required_metric_ids=(METRIC.metric_id,),
    )
    return features, artifacts, events, mapping, policy, event_id


def seed(
    features: FeatureStore,
    artifacts: ArtifactStore,
    *,
    actual: str = "",
    known: datetime | None = None,
    forecast: str = "2.0%",
    reference_date: str = "2026-09-30T00:00:00",
):
    received = known if known is not None else AT + timedelta(hours=1)
    row = source_row(actual, forecast, reference_date)
    body = canonical([row])
    uri = "https://api.tradingeconomics.com/calendar/country/united%20states/2026-10-01/2026-10-31"
    parsed = parse_consensus_row(
        row,
        METRIC,
        known_at=received,
        source_uri=uri,
        artifact_observation_id="0" * 64,
        row_index=0,
    )
    original = artifacts.put(
        body,
        source_id=parsed.source_id,
        source_uri=uri,
        known_at=received,
        media_type="application/json",
    )
    parsed = parse_consensus_row(
        row,
        METRIC,
        known_at=received,
        source_uri=uri,
        artifact_observation_id=original.observation_id,
        row_index=0,
    )
    features.write_features(
        [
            Feature(
                FEATURE_TYPE,
                MACRO_SYMBOL,
                received,
                parsed.model_dump(mode="json"),
                parsed.source_id,
            )
        ]
    )
    return parsed


def source_row(actual: str, forecast: str, reference_date: str) -> dict[str, object]:
    return {
        **RAW,
        "CalendarId": "synthetic-gdp-123",
        "Date": "2026-10-29T12:30:00",
        "Category": METRIC.category,
        "Event": METRIC.event,
        "Reference": "Q3",
        "ReferenceDate": reference_date,
        "Ticker": METRIC.ticker,
        "Symbol": METRIC.ticker,
        "Actual": actual,
        "Forecast": forecast,
        "SeasonallyAdjusted": "SA",
    }


def context(db: Path, as_of: datetime = CUTOFF, run_id: str = "synthetic-pre") -> StageContext:
    store = ResearchStore(db)
    run = store.create_run(run_id, "BTC-USDT-PERP", "4h", as_of)
    run = store.transition(run.run_id, ResearchStage.PREPARE, {}, run.version)
    executions = ExecutionStore(store)
    return StageContext(executions, run, executions.begin(run).attempt_id)
