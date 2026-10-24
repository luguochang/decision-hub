"""源时点、覆盖和原始阈值边界不能靠业务 JSON 扩权。"""

from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from packages.core_v3.errors import CoreError
from packages.core_v3.forecast.event_scenario_models import ScenarioPolicy
from packages.core_v3.research.event_assessment import assess_event, load_assessment
from packages.core_v3.research.event_freeze import EventInputFreezer, archive_configuration
from packages.core_v3.research.event_input_proof import load_pre_event
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.state_machine import ResearchStore
from tests.v3.events.test_surprise_assessment import setup_case
from tests.v3.events.test_surprise_support import AT, CUTOFF, SCHEDULED, context, inputs, seed


def test_missing_forecast_never_uses_te_forecast_or_previous(tmp_path: Path) -> None:
    features, artifacts, events, mapping, policy, event_id = inputs(tmp_path)
    seed(features, artifacts, forecast="")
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
    ref = freezer.freeze_pre_event(owner, event_id=event_id, policy_ref=p, mapping_refs=(m,))
    frozen = load_pre_event(ref, artifacts)
    assert frozen.metrics[0].consensus is None and frozen.metrics[0].reason == "missing_consensus"


def test_known_early_actual_blocks_pre_freeze_even_when_old_forecast_exists(tmp_path: Path) -> None:
    features, artifacts, events, mapping, policy, event_id = inputs(tmp_path)
    seed(features, artifacts)
    seed(features, artifacts, actual="2.3%", known=CUTOFF)
    p = archive_configuration(policy, artifacts, clock=lambda: AT)
    m = archive_configuration(mapping, artifacts, clock=lambda: AT)
    owner = context(artifacts.db_path)
    before = set(artifacts.directory.iterdir())
    with pytest.raises(CoreError):
        EventInputFreezer(
            features,
            artifacts,
            events,
            ExecutionStore(ResearchStore(artifacts.db_path)),
            clock=lambda: CUTOFF,
        ).freeze_pre_event(owner, event_id=event_id, policy_ref=p, mapping_refs=(m,))
    assert set(artifacts.directory.iterdir()) == before


def test_later_withdrawn_actual_does_not_fall_back_to_old_available_value(tmp_path: Path) -> None:
    features, artifacts, freezer, pre = setup_case(tmp_path)
    received = SCHEDULED + timedelta(seconds=20)
    seed(features, artifacts, actual="2.3%", known=received)
    seed(features, artifacts, actual="", known=received + timedelta(seconds=1))
    post = context(artifacts.db_path, received + timedelta(seconds=2), "synthetic-post")
    freezer.clock = lambda: received + timedelta(seconds=3)
    snapshot = freezer.freeze_actual(post, pre)
    result = load_assessment(
        assess_event(pre, snapshot, artifacts, features, clock=freezer.clock), artifacts
    )
    assert result.comparison.status == "unavailable" and result.comparison.covered == 0


@pytest.mark.parametrize(
    "field,value", [("epsilon", "0.1"), ("epsilon", 0), ("version", True), ("schema_version", 1.0)]
)
def test_nonzero_or_coerced_policy_is_not_silently_accepted(field: str, value: object) -> None:
    data: dict[str, object] = {
        "policy_id": "synthetic",
        "version": 1,
        "configured_at": AT,
        "required_metric_ids": ("synthetic",),
        field: value,
    }
    with pytest.raises(ValidationError):
        ScenarioPolicy.model_validate(data)


def test_same_quarter_label_from_a_different_year_is_not_comparable(tmp_path: Path) -> None:
    features, artifacts, freezer, pre = setup_case(tmp_path)
    received = SCHEDULED + timedelta(seconds=20)
    seed(features, artifacts, actual="2.3%", known=received, reference_date="2025-09-30T00:00:00")
    post = context(artifacts.db_path, received + timedelta(seconds=1), "synthetic-post")
    freezer.clock = lambda: received + timedelta(seconds=2)
    snapshot = freezer.freeze_actual(post, pre)
    result = load_assessment(
        assess_event(pre, snapshot, artifacts, features, clock=freezer.clock), artifacts
    )
    assert result.comparison.covered == 0 and result.comparison.status == "unavailable"
