"""Read-only recovery explanation; metadata never grants a write or report read."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr


class ReportRecoveryStatusV1(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    schema_version: Literal["research-report-recovery-status.v1"]
    run_id: Annotated[StrictStr, Field(min_length=1, max_length=128)]
    request_id: Annotated[StrictStr, Field(min_length=1, max_length=128)]
    generation: Annotated[StrictInt, Field(ge=0)]
    state_version: Annotated[StrictInt, Field(ge=1)]
    state: Literal["queued", "prepared", "confirmed", "unconfirmed", "cancelled", "revoked"]
    reason_code: Annotated[StrictStr, Field(pattern=r"^[a-z0-9_]{1,160}$")] | None
    source_abi: Literal["publication-source-snapshot-read.v2"] | None
    action: Literal["not_applicable", "owner_request_required", "new_research_required", "review_required"]
    proof_scope: Literal["metadata_prechecks_only"]
