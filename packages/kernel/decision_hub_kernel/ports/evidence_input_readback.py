"""Saved evidence inputs; verification is not acquisition or financial permission."""

from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator


class EvidenceInputAdoptionV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    fact_id: str
    fact_version_id: str
    fact_payload_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    use_mode: Literal["fresh", "reused", "legacy"]
    as_of: AwareDatetime
    adopted_at: AwareDatetime
    known_at: AwareDatetime
    recorded_at: AwareDatetime


class EvidenceInputBodyV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    kind: Literal[
        "normalized_fact_version", "http_response", "coverage_manifest",
        "historical_partition", "event_window", "document_asset",
    ]
    reference: str
    media_type: str
    body_base64: str
    body_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    byte_count: int = Field(ge=0)
    endpoint: str | None = None
    capture_id: str | None = None
    capture_status_code: int | None = None
    started_at: AwareDatetime | None = None
    completed_at: AwareDatetime | None = None
    recorded_at: AwareDatetime | None = None
    known_at: AwareDatetime | None = None
    adoption: EvidenceInputAdoptionV1 | None = None
    proof_scope: Literal["saved_normalized_fact", "saved_call_input_set", "saved_archive"]


class EvidenceInputReadbackV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    schema_version: Literal["research-evidence-input-readback.v1"] = (
        "research-evidence-input-readback.v1"
    )
    run_id: str
    evidence_id: str
    source_id: str
    evidence_content_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    excerpt_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    parsed_version_id: str | None
    parser_version: str | None
    content_ref: str | None
    structured_payload_ref: str | None
    published_at: AwareDatetime | None
    observed_at: AwareDatetime
    received_at: AwareDatetime
    evidence_accepted_at: AwareDatetime
    status: Literal["verified", "not_recorded", "unsupported"]
    missing_codes: tuple[str, ...]
    bodies: tuple[EvidenceInputBodyV1, ...]
    owner_binding_verified: Literal[True] = True
    historical_pit_verified: Literal[False] = False
    financial_qualified: Literal[False] = False

    @model_validator(mode="after")
    def actual_body_required(self) -> "EvidenceInputReadbackV1":
        if (self.status == "verified") != bool(self.bodies):
            raise ValueError("research_evidence_input_full_body_required")
        if self.status != "verified" and not self.missing_codes:
            raise ValueError("research_evidence_input_missing_reason_required")
        return self
