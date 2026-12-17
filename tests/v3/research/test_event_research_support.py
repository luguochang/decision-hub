"""合成CPI完整来源/真实临时Store；不冒充实际BLS、TE或模型。"""

from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from packages.core_v3.events.storage import EventStore
from packages.core_v3.feature_store.consensus_models import MetricSpec, canonical
from packages.core_v3.feature_store.consensus_parser import parse_consensus_row
from packages.core_v3.feature_store.release_models import MetricIdentity, MetricMapping
from packages.core_v3.feature_store.storage import Feature, FeatureStore
from packages.core_v3.forecast.causal_graph_models import EvidenceReference
from packages.core_v3.forecast.event_scenario_models import ScenarioPolicy
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.event_freeze import archive_configuration
from packages.core_v3.research.event_input_proof import EventReference
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.state_machine import ResearchStage, ResearchStore
from tests.v3.events.test_events_support import ingest
from tests.v3.feature_store.test_calendar_bls_support import BLS_HTML, bls_source
from tests.v3.feature_store.test_calendar_support import AT
from tests.v3.feature_store.test_consensus_support import RAW

CUTOFF = AT + timedelta(days=1)
WRITTEN = CUTOFF + timedelta(seconds=1)
URI = "https://api.tradingeconomics.com/calendar/country/united%20states/2026-11-01/2026-11-30"


@dataclass
class EventEnvironment:
    features: FeatureStore
    artifacts: ArtifactStore
    events: EventStore
    runs: ResearchStore
    executions: ExecutionStore
    event_id: str
    policy_ref: EventReference
    mapping_refs: tuple[EventReference, ...]
    sources: tuple[EvidenceReference, ...]
    workspace: Path

    def context(self, run_id: str = "synthetic-event", horizon: str = "4h") -> StageContext:
        run = self.runs.create_run(run_id, "BTC-USDT-PERP", horizon, CUTOFF)
        run = self.runs.transition(run_id, ResearchStage.PREPARE, {}, run.version)
        owner = self.executions.begin(run)
        return StageContext(self.executions, run, owner.attempt_id)


def evidence(artifacts: ArtifactStore, identity: str) -> EvidenceReference:
    item = artifacts.get_observation(identity)
    assert item is not None
    return EvidenceReference(
        observation_id=item.observation_id,
        content_sha256=item.content_sha256,
        source_id=item.source_id,
        known_at=item.known_at,
        source_kind="synthetic",
    )


def metric_mapping(artifacts: ArtifactStore, event_id: str, core: bool) -> MetricMapping:
    axis = "core" if core else "headline"
    metric = MetricSpec(
        metric_id=f"us.cpi.{axis}.mom",
        family="CPI",
        country="United States",
        ticker=f"SYNTHETIC-CPI-{axis}",
        category=f"Synthetic {axis} CPI MoM",
        event=f"Synthetic {axis} CPI MoM",
        unit="%",
    )
    original = artifacts.put(
        f"SYNTHETIC {axis} CPI MoM SA percent initial mapping".encode(),
        source_id=f"synthetic:mapping:{axis}",
        source_uri=f"https://example.org/synthetic-cpi/{axis}",
        known_at=AT,
        media_type="text/plain",
    )
    return MetricMapping(
        mapping_id=f"synthetic:cpi:{axis}",
        configured_at=AT,
        identity=MetricIdentity(
            metric_id=metric.metric_id,
            family="CPI",
            release_id=event_id,
            reference_period="2026-10",
            seasonal_adjustment="SA",
            statistical_basis="core_mom" if core else "headline_mom",
            phase="initial",
            unit="%",
            rate_basis="not_applicable",
        ),
        provider_event_id=f"synthetic-cpi-{axis}",
        provider_reference="Oct",
        provider_reference_date="2026-10-31T00:00:00",
        metric=metric,
        supporting_observation_ids=(original.observation_id,),
    )


def seed_consensus(env: EventEnvironment, mapping: MetricMapping, value: str) -> EvidenceReference:
    view = env.events.read_as_of(env.event_id, CUTOFF)
    assert view is not None and view.schedule.scheduled_at is not None
    row = {
        **RAW,
        "CalendarId": mapping.provider_event_id,
        "Category": mapping.metric.category,
        "Event": mapping.metric.event,
        "Ticker": mapping.metric.ticker,
        "Date": view.schedule.scheduled_at.isoformat(),
        "Reference": "Oct",
        "ReferenceDate": mapping.provider_reference_date,
        "Forecast": value,
        "SeasonallyAdjusted": "SA",
    }
    known = AT + timedelta(hours=1)
    first = parse_consensus_row(
        row,
        mapping.metric,
        known_at=known,
        source_uri=URI,
        artifact_observation_id="0" * 64,
        row_index=0,
    )
    raw = env.artifacts.put(
        canonical([row]),
        source_id=first.source_id,
        source_uri=URI,
        known_at=known,
        media_type="application/json",
    )
    item = parse_consensus_row(
        row,
        mapping.metric,
        known_at=known,
        source_uri=URI,
        artifact_observation_id=raw.observation_id,
        row_index=0,
    )
    env.features.write_features(
        [
            Feature(
                "economic_consensus",
                "MACRO:US",
                known,
                item.model_dump(mode="json"),
                item.source_id,
            )
        ]
    )
    return evidence(env.artifacts, raw.observation_id)


def environment(root: Path) -> EventEnvironment:
    db = root / "events.db"
    features, artifacts = FeatureStore(db), ArtifactStore(db, root / "raw")
    events, runs = EventStore(db, artifacts), ResearchStore(db)
    ingest(artifacts, events, bls_source(artifacts), AT + timedelta(minutes=1), BLS_HTML)
    event_id = events.event_ids()[0]
    mappings = tuple(metric_mapping(artifacts, event_id, core) for core in (False, True))
    policy = ScenarioPolicy(
        policy_id="synthetic:cpi-zero",
        version=1,
        configured_at=AT,
        required_metric_ids=tuple(m.metric.metric_id for m in mappings),
    )
    result = EventEnvironment(
        features,
        artifacts,
        events,
        runs,
        ExecutionStore(runs),
        event_id,
        archive_configuration(policy, artifacts, clock=lambda: AT),
        tuple(archive_configuration(m, artifacts, clock=lambda: AT) for m in mappings),
        (),
        root / "workspace",
    )
    sources = tuple(
        seed_consensus(result, m, value)
        for m, value in zip(mappings, ("0.2%", "0.3%"), strict=True)
    )
    for text in (
        "SYNTHETIC shared materials can correlate subjective estimates.",
        "SYNTHETIC CPI alone does not identify crypto causality.",
    ):
        raw = artifacts.put(
            text.encode(),
            source_id="synthetic:context:" + str(len(sources)),
            source_uri="https://example.org/synthetic-context",
            known_at=AT,
            media_type="text/plain; charset=utf-8",
        )
        sources = (*sources, evidence(artifacts, raw.observation_id))
    result.sources = sources
    return result
