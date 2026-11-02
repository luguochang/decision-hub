"""Reject new repair turns that cannot satisfy perpetual review authority.

Historical repair prompt readers and explicit unreviewed packet consumers keep
their existing behavior. This policy belongs only to automatic paid dispatch.
"""

from packages.contracts_py.decision_hub_contracts import ResearchSessionRequest
from packages.kernel.decision_hub_kernel.ports.research_synthesis_protocol import (
    synthesis_protocol,
)
from packages.kernel.decision_hub_kernel.ports.runtime import AgentExecutionError


def assert_synthesis_repair_supported(request: ResearchSessionRequest) -> None:
    if synthesis_protocol(request.output_schema_ref) == "decision_v2":
        raise AgentExecutionError(
            "research_perpetual_repair_unsupported",
            "Automatic perpetual synthesis repair cannot authorize a new "
            "preparation or independent review generation. The original "
            "generation must complete its preparation, review and finalization.",
            retryable=False,
            provider_id="dsh-web",
            origin="orchestration",
            cause_code="perpetual_original_generation_required",
        )
