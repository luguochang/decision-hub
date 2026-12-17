"""Same canonical wire controls as TS; findings are not financial receipts."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from packages.contracts_py.decision_hub_contracts import IndependentReviewReceiptV2

CASES = json.loads(
    (Path(__file__).parents[1] / "fixtures/independent_review_cases.json").read_text(
        encoding="utf-8"
    )
)


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["name"])
def test_independent_review_canonical_wire(case):
    if case["valid"]:
        parsed = IndependentReviewReceiptV2.model_validate_json(json.dumps(case["payload"]))
        assert parsed.model_dump(mode="json") == case["payload"]
    else:
        with pytest.raises(ValidationError):
            IndependentReviewReceiptV2.model_validate_json(json.dumps(case["payload"]))
