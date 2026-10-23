"""统一领域失败的身份与可追溯上下文，避免错误被降格为成功。"""

from enum import StrEnum


class ErrorCode(StrEnum):
    FEATURE_NOT_FOUND = "feature_not_found"
    FEATURE_IMMUTABLE_VIOLATION = "feature_immutable_violation"
    PROBABILITY_SUM_INVALID = "probability_sum_invalid"
    BASE_RATE_INSUFFICIENT = "base_rate_insufficient"
    STAGE_TRANSITION_INVALID = "stage_transition_invalid"
    DSH_SESSION_TIMEOUT = "dsh_session_timeout"
    DSH_SESSION_CANCELLED = "dsh_session_cancelled"
    EVIDENCE_INSUFFICIENT = "evidence_insufficient"
    REVIEW_REJECTED = "review_rejected"
    PAPER_INSUFFICIENT_EQUITY = "paper_insufficient_equity"
    PAPER_POSITION_NOT_FOUND = "paper_position_not_found"
    CASSETTE_NOT_FOUND = "cassette_not_found"
    REPLAY_MISMATCH = "replay_mismatch"


class CoreError(Exception):
    def __init__(self, code: ErrorCode, message: str, **context: object) -> None:
        self.code = code
        self.message = message
        self.context = dict(context)
        super().__init__(f"[{code.value}] {message}")

    def as_log_fields(self) -> dict[str, object]:
        return {
            "error_code": self.code.value,
            "message": self.message,
            "context": dict(self.context),
        }
