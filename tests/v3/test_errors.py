"""领域异常必须保留可追溯错误码和结构化上下文。"""

import json

import pytest

from packages.core_v3.errors import CoreError, ErrorCode


@pytest.mark.parametrize("code", list(ErrorCode))
def test_error_preserves_code_message_and_context(code: ErrorCode) -> None:
    error = CoreError(code, "特征不可修改", source_id="okx:example", count=2)

    assert isinstance(error, Exception)
    assert isinstance(code, str)
    assert error.code is code
    assert error.message == "特征不可修改"
    assert error.context == {"source_id": "okx:example", "count": 2}
    assert str(error) == f"[{code.value}] 特征不可修改"
    assert error.args == (str(error),)


def test_error_fields_can_be_logged_as_structured_json() -> None:
    error = CoreError(ErrorCode.DSH_SESSION_TIMEOUT, "研究会话超时", request_id="request-1")

    fields = error.as_log_fields()
    record = json.loads(json.dumps({"event": "research_failed", **fields}))

    assert record == {
        "event": "research_failed",
        "error_code": "dsh_session_timeout",
        "message": "研究会话超时",
        "context": {"request_id": "request-1"},
    }
    fields["context"] = {}
    assert error.context == {"request_id": "request-1"}


def test_error_context_remains_separate_from_reserved_log_fields() -> None:
    error = CoreError(ErrorCode.CASSETTE_NOT_FOUND, "录制不存在", error_code="untrusted")

    assert error.as_log_fields()["error_code"] == "cassette_not_found"
    assert error.context["error_code"] == "untrusted"


def test_architecture_error_contract_is_exact() -> None:
    assert {code.value for code in ErrorCode} == {
        "feature_not_found",
        "feature_immutable_violation",
        "probability_sum_invalid",
        "base_rate_insufficient",
        "stage_transition_invalid",
        "dsh_session_timeout",
        "dsh_session_cancelled",
        "evidence_insufficient",
        "review_rejected",
        "paper_insufficient_equity",
        "paper_position_not_found",
        "cassette_not_found",
        "replay_mismatch",
    }
