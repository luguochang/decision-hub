"""五族合成 TE 原件→纯关系→原件重算；不冒充 BLS 官方日历已接通。"""

from datetime import timedelta
from pathlib import Path

import pytest

from packages.core_v3.feature_store.consensus_models import (
    EconomicConsensusObservation,
    EconomicFamily,
    MetricSpec,
    canonical,
)
from packages.core_v3.feature_store.consensus_parser import parse_consensus_row
from packages.core_v3.feature_store.consensus_query import verify_consensus_feature
from packages.core_v3.feature_store.release_models import MetricIdentity
from packages.core_v3.feature_store.storage import Feature
from packages.core_v3.forecast.event_scenario_models import MetricInput
from packages.core_v3.forecast.event_surprise import compare_metrics
from packages.core_v3.research.artifacts import ArtifactStore
from tests.v3.feature_store.test_consensus_support import KNOWN, RAW


@pytest.mark.parametrize(
    "family,metric_id,basis,phase,rate_basis,unit,forecast,actual,delta",
    [
        (
            "CPI",
            "us.cpi.headline.yoy",
            "headline_yoy",
            "initial",
            "not_applicable",
            "%",
            "3.2%",
            "3.5%",
            "0.3",
        ),
        (
            "PCE",
            "us.pce.core.mom",
            "core_mom",
            "initial",
            "not_applicable",
            "%",
            "0.2%",
            "0.3%",
            "0.1",
        ),
        (
            "NFP",
            "us.nfp.change",
            "employment_change",
            "initial",
            "not_applicable",
            "K",
            "100K",
            "150K",
            "50000",
        ),
        (
            "GDP",
            "us.gdp.real.qoq",
            "real_qoq_annualized",
            "advance",
            "not_applicable",
            "%",
            "2.0%",
            "2.3%",
            "0.3",
        ),
        (
            "FOMC",
            "us.fomc.upper",
            "target_rate",
            "decision",
            "target_upper",
            "%",
            "4.25%",
            "4.50%",
            "0.25",
        ),
    ],
)
def test_synthetic_five_family_sources_recompute_without_http(
    tmp_path: Path,
    family: EconomicFamily,
    metric_id: str,
    basis: str,
    phase: str,
    rate_basis: str,
    unit: str,
    forecast: str,
    actual: str,
    delta: str,
) -> None:
    artifacts = ArtifactStore(tmp_path / "case.db", tmp_path / "raw")
    metric, identity = _models(family, metric_id, basis, phase, rate_basis, unit)
    before, after = _record_pair(artifacts, metric, forecast, actual)
    assert before.consensus is not None and after.actual is not None
    values = MetricInput(
        identity=identity,
        actual_identity=identity,
        actual=after.actual.value,
        consensus=before.consensus.value,
        actual_observation_id=after.artifact_observation_id,
        consensus_observation_id=before.artifact_observation_id,
    )
    result = compare_metrics((values,))
    original = artifacts.put(
        canonical(values.model_dump(mode="json")),
        source_id="synthetic-inputs",
        source_uri="event-inputs://synthetic-five-families",
        known_at=after.known_at + timedelta(seconds=1),
        media_type="application/json",
    )
    reopened = ArtifactStore(artifacts.db_path, artifacts.directory)
    restored = MetricInput.model_validate_json(reopened.read(original.content_sha256))
    assert compare_metrics((restored,)) == result
    assert result.metrics[0].difference == delta and result.metrics[0].relation == "above_consensus"
    assert after.historical_vintage_verified is False


def _models(
    family: EconomicFamily, metric_id: str, basis: str, phase: str, rate_basis: str, unit: str
):
    metric = MetricSpec.model_validate(
        {
            "metric_id": metric_id,
            "family": family,
            "country": "United States",
            "ticker": "SYNTHETIC-" + family,
            "category": "Synthetic " + family,
            "event": "Synthetic " + family + (" Advance" if family == "GDP" else ""),
            "unit": unit,
        }
    )
    identity = MetricIdentity.model_validate(
        {
            "metric_id": metric_id,
            "family": family,
            "release_id": "synthetic-physical-release",
            "reference_period": "2026-Q3" if family == "GDP" else "2026-10",
            "seasonal_adjustment": "not_applicable" if family == "FOMC" else "SA",
            "statistical_basis": basis,
            "phase": phase,
            "unit": unit,
            "rate_basis": rate_basis,
        }
    )
    return metric, identity


def _record_pair(artifacts: ArtifactStore, metric: MetricSpec, forecast: str, actual: str):
    observations: list[EconomicConsensusObservation] = []
    for index, value in enumerate(("", actual)):
        row = {
            **RAW,
            "Ticker": metric.ticker,
            "Event": metric.event,
            "Category": metric.category,
            "Unit": metric.unit,
            "Actual": value,
            "Forecast": forecast,
            "Previous": forecast,
            "Revised": forecast,
            "TEForecast": forecast,
            "Reference": "Q3" if metric.family == "GDP" else "Oct",
            "ReferenceDate": "2026-09-30T00:00:00"
            if metric.family == "GDP"
            else "2026-10-31T00:00:00",
            "SeasonalAdjustment": None if metric.family == "FOMC" else "SA",
        }
        known_at = KNOWN + timedelta(days=index * 20)
        uri = "https://api.tradingeconomics.com/calendar/country/united%20states/2026-11-01/2026-11-30"
        parsed = parse_consensus_row(
            row,
            metric,
            known_at=known_at,
            source_uri=uri,
            artifact_observation_id="0" * 64,
            row_index=0,
        )
        original = artifacts.put(
            canonical([row]),
            source_id=parsed.source_id,
            source_uri=uri,
            known_at=known_at,
            media_type="application/json",
        )
        parsed = parse_consensus_row(
            row,
            metric,
            known_at=known_at,
            source_uri=uri,
            artifact_observation_id=original.observation_id,
            row_index=0,
        )
        observations.append(
            verify_consensus_feature(
                Feature(
                    "economic_consensus",
                    "MACRO:US",
                    known_at,
                    parsed.model_dump(mode="json"),
                    parsed.source_id,
                ),
                artifacts,
            )
        )
    return observations[0], observations[1]
