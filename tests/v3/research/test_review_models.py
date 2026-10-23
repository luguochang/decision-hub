"""审核原答有一致的批准/退回语义，不允许模型回写价格或概率。"""

import json
from typing import cast

import pytest
from pydantic import ValidationError

from packages.core_v3.research.review_models import ReviewResponse
from packages.core_v3.research.state_machine import JsonValue


def response() -> dict[str, JsonValue]:
    return {"verdict": "approve", "summary": "合成审核未发现重大问题。", "findings": []}


@pytest.mark.parametrize(
    "kind",
    [
        "verdict",
        "summary",
        "blank_summary",
        "extra",
        "revise_empty",
        "approve_major",
        "approve_critical",
        "severity",
        "message",
        "blank_message",
        "citation_blank",
        "citation_repeat",
        "finding_extra",
        "nan",
    ],
)
def test_invalid_review_response_is_rejected(kind: str) -> None:
    raw = response()
    finding: dict[str, JsonValue] = {
        "severity": "minor",
        "message": "合成提示。",
        "evidence_source_ids": [],
    }
    if kind == "verdict":
        raw["verdict"] = "auto_approve"
    elif kind in ("summary", "blank_summary"):
        raw["summary"] = "" if kind == "summary" else "   "
    elif kind == "extra":
        raw["price"] = "100"
    elif kind == "revise_empty":
        raw["verdict"] = "revise"
    elif kind == "nan":
        raw["summary"] = float("nan")
    else:
        raw["findings"] = [finding]
        if kind in ("approve_major", "approve_critical"):
            finding["severity"] = kind.removeprefix("approve_")
        elif kind == "severity":
            finding["severity"] = "unknown"
        elif kind in ("message", "blank_message"):
            finding["message"] = "" if kind == "message" else "  "
        elif kind in ("citation_blank", "citation_repeat"):
            finding["evidence_source_ids"] = [""] if kind == "citation_blank" else ["x", "x"]
        else:
            finding["invented_price"] = "100"
    with pytest.raises(ValidationError):
        ReviewResponse.model_validate_json(json.dumps(raw))


def test_minor_approval_and_explicit_revise_findings_are_retained() -> None:
    raw = response()
    finding: dict[str, JsonValue] = {
        "severity": "minor",
        "message": "合成建议保留来源说明。",
        "evidence_source_ids": [],
    }
    raw["findings"] = [finding]
    approved = ReviewResponse.model_validate_json(json.dumps(raw))
    assert approved.verdict == "approve" and approved.findings[0].severity == "minor"
    finding["severity"] = "critical"
    raw["verdict"] = "revise"
    revised = ReviewResponse.model_validate_json(json.dumps(raw))
    assert revised.verdict == "revise"
    assert revised.findings[0].message == finding["message"]
    assert revised.findings[0].evidence_source_ids == ()
    assert cast(dict[str, JsonValue], revised.model_dump(mode="json")) == raw
