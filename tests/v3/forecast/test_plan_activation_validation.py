"""激活条款是原件绑定的程序结果，不能只靠文本或可复制模型冒充已核验。"""

from pathlib import Path
from typing import cast

import pytest
from pydantic import ValidationError

from packages.core_v3.forecast.base_rate_models import canonical_bytes
from packages.core_v3.forecast.input_models import digest
from packages.core_v3.forecast.plan_models import PlanBundle
from packages.core_v3.forecast.plan_policy import PlanVersion
from packages.core_v3.forecast.planner import build_plan
from packages.core_v3.research.state_machine import JsonValue

from .test_plan_support import plan_case


@pytest.fixture
async def activation_plan(db_path: Path) -> PlanBundle:
    return build_plan(*await plan_case(db_path), schema_version=cast(PlanVersion, 4))


@pytest.mark.parametrize(
    "damage",
    [
        "missing",
        "authorized",
        "numeric_false",
        "state",
        "selected",
        "binding",
        "leader",
        "leader_duplicate",
        "probability",
        "net",
        "shared",
        "independence",
        "calibrated",
        "pit",
        "side_order",
        "side_duplicate",
        "price_authorizes",
        "continue_empty",
        "release_empty",
        "requirement_passed",
        "requirement_reworded",
        "unknown_resolved",
        "unknown_effect",
        "recheck",
    ],
)
def test_activation_tampering_is_rejected_even_if_outer_json_is_well_formed(
    activation_plan: PlanBundle, damage: str
) -> None:
    raw = activation_plan.model_dump(mode="json")
    before = digest(raw)
    item = raw["activation"]
    audit = item["selection_audit"]
    if damage == "missing":
        raw.pop("activation")
    elif damage in ("authorized", "numeric_false"):
        item["execution_authorized"] = True if damage == "authorized" else 0
    elif damage == "state":
        item["state"] = "active"
    elif damage == "selected":
        item["selected_candidate"] = "short"
    elif damage == "binding":
        item["source_binding"]["evidence_sha256"] = "0" * 64
    elif damage in ("leader", "leader_duplicate"):
        audit["directional_leaders"] = ["down"] if damage == "leader" else ["up", "up"]
    elif damage == "probability":
        audit["probabilities"] = {"up": 0.2, "down": 0.7, "neutral": 0.1}
    elif damage == "net":
        audit["target_net_return"] = "100"
    elif damage == "shared":
        audit["shared_evidence_source_ids"] = ["invented:source"]
    elif damage == "independence":
        audit["view_independence"] = "verified"
    elif damage in ("calibrated", "pit"):
        audit["calibrated" if damage == "calibrated" else "historical_point_in_time"] = True
    elif damage in ("side_order", "side_duplicate"):
        item["sides"] = (
            list(reversed(item["sides"])) if damage == "side_order" else [item["sides"][0]] * 2
        )
    elif damage == "price_authorizes":
        item["sides"][0]["price_trigger_authorizes"] = True
    elif damage in ("continue_empty", "release_empty"):
        item["sides"][0][
            "continue_watch" if damage == "continue_empty" else "release_requirements"
        ] = []
    elif damage in ("requirement_passed", "requirement_reworded"):
        requirement = item["sides"][0]["release_requirements"][0]
        requirement["status" if damage == "requirement_passed" else "description"] = "passed"
    elif damage in ("unknown_resolved", "unknown_effect"):
        item["unknown_factors"][0]["knowledge" if damage == "unknown_resolved" else "effect"] = (
            "known" if damage == "unknown_resolved" else "execution_blocker"
        )
    else:
        item["recheck_requirements"] = []
    assert digest(raw) != before
    with pytest.raises(ValidationError):
        PlanBundle.model_validate_json(canonical_bytes(raw))


def test_activation_source_binding_and_every_serialized_clause_are_inside_plan_hash(
    activation_plan: PlanBundle,
) -> None:
    activation = activation_plan.activation
    assert activation is not None
    bound = activation.source_binding
    assert bound.inputs_sha256 == activation_plan.inputs_sha256
    assert bound.forecast_sha256 == activation_plan.forecast_sha256
    assert bound.costs_sha256 == activation_plan.cost_inputs_sha256
    assert bound.evidence_sha256 == activation_plan.forecast.input_manifest["evidence_sha256"]
    raw: dict[str, JsonValue] = cast(dict[str, JsonValue], activation_plan.model_dump(mode="json"))
    assert "activation" in raw and digest(raw) != digest(
        {k: v for k, v in raw.items() if k != "activation"}
    )
