"""Wire codec controls; synthetic records do not authenticate Host or source evidence."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest
import yaml
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from packages.contracts_py import decision_hub_contracts
from packages.contracts_py.decision_hub_contracts.generated import provider_input
from packages.contracts_py.decision_hub_contracts.provider_input_contract_base import (
    provider_input_format_checker,
)

ROOT = Path(__file__).resolve().parents[2]
CASES = json.loads((ROOT / "tests/fixtures/provider_input_cases.json").read_text("utf-8"))
DOCUMENT = yaml.safe_load(
    (ROOT / "contracts/schemas/provider_input.schema.yaml").read_text("utf-8")
)


@pytest.mark.parametrize("sample", CASES, ids=[sample["name"] for sample in CASES])
def test_provider_input_canonical_and_python_wire_shape(sample):
    validator = Draft202012Validator(
        {"$defs": DOCUMENT["$defs"], "$ref": f"#/$defs/{sample['definition']}"},
        format_checker=provider_input_format_checker(),
    )
    name = "".join(part.title() for part in sample["definition"].split("_"))
    model = getattr(provider_input, name)
    assert getattr(decision_hub_contracts, name) is model
    canonical = validator.is_valid(sample["value"])
    try:
        result = model.model_validate_json(json.dumps(sample["value"], ensure_ascii=False))
        result_again = model.model_validate(sample["value"])
        python = result == result_again
    except (ValueError, TypeError):
        python = False
    assert canonical == python == sample["expected"]


def test_provider_input_recorded_constructs_with_actual_aware_datetime_values():
    def aware(value):
        if isinstance(value, dict):
            return {
                key: datetime.fromisoformat(item)
                if key in {"known_at", "recorded_at", "started_at"} else aware(item)
                for key, item in value.items()
            }
        return value

    for sample in (value for value in CASES if value["expected"]):
        name = "".join(part.title() for part in sample["definition"].split("_"))
        model = getattr(provider_input, name)
        result = model(**aware(sample["value"]))
        assert model.model_validate_json(result.model_dump_json()) == result
    scope = next(value["value"]["host_scope"] for value in CASES if value["expected"]
                 and value["definition"] == "research_provider_input_submit")
    with pytest.raises(ValidationError, match="timezone_required"):
        provider_input.ResearchProviderHostScope(**{
            **scope, "started_at": datetime(2026, 10, 8, 2),
        })
