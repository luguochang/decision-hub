"""模型原答只提供观点，不能冒充本地证明或省略引用。"""

import json

import pytest
from pydantic import ValidationError

from packages.core_v3.errors import CoreError
from packages.core_v3.forecast.llm_models import ForecastResponse


def response(**changes: object) -> str:
    return json.dumps(
        {
            "probabilities": {"up": 0.5, "down": 0.25, "neutral": 0.25},
            "adjustment_reason": "合成观点。",
            "evidence_source_ids": ["synthetic:source"],
            **changes,
        }
    )


def test_model_reply_has_only_business_fields_without_fabricated_proof() -> None:
    value = ForecastResponse.model_validate_json(response())
    assert value.evidence_source_ids == ("synthetic:source",)
    assert value.adjustment_reason == "合成观点。"
    with pytest.raises(ValidationError):
        ForecastResponse.model_validate_json(response(session_id="invented"))


@pytest.mark.parametrize(
    "changes",
    [
        {"adjustment_reason": " "},
        {"evidence_source_ids": []},
        {"evidence_source_ids": [""]},
        {"evidence_source_ids": ["same", "same"]},
    ],
)
def test_missing_reason_or_citations_cannot_be_accepted(changes: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        ForecastResponse.model_validate_json(response(**changes))


def test_probability_schema_does_not_coerce_strings_or_bools() -> None:
    for value in ("0.5", True):
        with pytest.raises((ValidationError, CoreError)):
            ForecastResponse.model_validate_json(
                response(probabilities={"up": value, "down": 0.25, "neutral": 0.25})
            )
