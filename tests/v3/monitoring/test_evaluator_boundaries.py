from datetime import timedelta
from decimal import localcontext
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from packages.core_v3.monitoring.evaluator import evaluate
from packages.core_v3.monitoring.evaluator_models import MonitorPolicy
from packages.core_v3.monitoring.models import MonitorSpec

from .test_checks import NOW
from .test_evaluator_support import point, setup


@pytest.mark.parametrize(
    "field", ["grace_seconds", "request_timeout_seconds", "collection_budget_seconds"]
)
def test_policy_fixed_integer_values_reject_floating_substitutes(field: str) -> None:
    raw = MonitorPolicy().model_dump(mode="python")
    raw[field] = float(raw[field])
    with pytest.raises(ValidationError):
        MonitorPolicy.model_validate(raw)


def test_crossing_equality_and_original_decimal_comparison_ignore_ambient_precision(
    tmp_path: Path,
) -> None:
    store, view = setup(tmp_path)
    tick = NOW + timedelta(minutes=1)
    current = point(store, 1, "79999.999999999999999999999999999999999999999")
    previous = point(store, 0, "80000")
    checked = NOW + timedelta(seconds=5)
    store.clock = lambda: checked
    log = store.record_check(
        view.revision.monitor_id,
        revision=1,
        generation=1,
        tick_at=NOW,
        evaluation=evaluate(view, tick_at=NOW, checked_at=checked, current=previous),
    ).log
    with localcontext() as ctx:
        ctx.prec = 2
        result = evaluate(
            view,
            tick_at=tick,
            checked_at=tick + timedelta(seconds=5),
            current=current,
            previous=log,
            previous_observation=previous,
        )
    assert result.result == "match"


def test_event_metric_and_expiry_have_distinct_real_results(tmp_path: Path) -> None:
    store, view = setup(tmp_path)
    common = view.revision.spec.model_dump(mode="python")
    for origin, condition, reason in (
        (
            "event",
            {
                "kind": "event_phase",
                "event_id": "synthetic",
                "pack_id": "v1",
                "family": "CPI",
                "phase": "release",
            },
            "event_source_not_connected",
        ),
        (
            "metric",
            {
                "kind": "metric_threshold",
                "metric": "open_interest",
                "operator": "gt",
                "threshold": "1",
            },
            "unsupported_metric",
        ),
    ):
        spec = MonitorSpec.model_validate(
            {
                **common,
                "origin": origin,
                "condition": condition,
                "expires_at": NOW + timedelta(seconds=10),
            }
        )
        monitor_id = str(uuid4())
        store.create(monitor_id, spec, command_id=str(uuid4()))
        changed = store.get(monitor_id)
        assert changed is not None
        result = evaluate(changed, tick_at=NOW, checked_at=NOW + timedelta(seconds=5))
        assert result.result == "unknown" and result.reason == reason
        expired = evaluate(changed, tick_at=NOW, checked_at=NOW + timedelta(seconds=10))
        assert expired.result == "expired"
