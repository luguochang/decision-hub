"""审核可见的执行前置事实；本契约不签发任何交易许可。"""

from typing import Literal

from pydantic import Field, field_validator

from packages.core_v3.forecast.base_rate_models import BaseRateModel, Direction

type RequirementId = Literal[
    "no_execution_authorization",
    "research_validity",
    "independent_review",
    "execution_verification",
    "unknown_risk_disposition",
    "research_revalidation",
    "explicit_paper_confirmation",
    "instrument_parameters",
    "actual_entry_price_time",
    "actual_exit_clock",
    "quantity_margin_parameters",
    "actual_fees",
    "actual_funding",
    "execution_costs",
    "candidate_selection",
]
type ActivationSide = Literal["long", "short"]
type CandidateSelection = Literal["long", "short", "watch"]


class UnactivatedModel(BaseRateModel):
    @field_validator(
        "execution_authorized",
        "price_trigger_authorizes",
        "calibrated",
        "historical_point_in_time",
        mode="before",
        check_fields=False,
    )
    @classmethod
    def exact_false(cls, value: object) -> Literal[False]:
        if type(value) is not bool or value is not False:
            raise ValueError("未核验的执行许可与校准事实必须是精确false，不能用数字替代。")
        return False


class ActivationRequirement(BaseRateModel):
    id: RequirementId
    description: str = Field(min_length=1)
    status: Literal["unverified"] = "unverified"


class ActivationUnknown(BaseRateModel):
    factor: Literal[
        "calendar", "event_overlap", "professional_evidence", "liquidity", "weekend_impact"
    ]
    knowledge: Literal["not_connected", "unknown", "not_measured", "not_verified"]
    effect: Literal["research_limitation", "execution_blocker"]
    requirement: str = Field(min_length=1)


class ActivationSources(BaseRateModel):
    inputs_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    forecast_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    costs_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    evidence_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class SelectionAudit(UnactivatedModel):
    policy: Literal["unique_direction_geometry_positive_target_v1"] = (
        "unique_direction_geometry_positive_target_v1"
    )
    directional_leaders: tuple[Direction, ...]
    probabilities: dict[Direction, float]
    geometry_valid: bool
    target_net_return: str | None
    shared_evidence_source_ids: tuple[str, ...]
    view_independence: Literal["not_established"] = "not_established"
    calibrated: Literal[False] = False
    historical_point_in_time: Literal[False] = False
    interpretation: str = Field(min_length=1)


class SideActivation(UnactivatedModel):
    side: ActivationSide
    candidate_status: Literal["selected", "not_selected", "watch"]
    state: Literal["unactivated"] = "unactivated"
    price_trigger_authorizes: Literal[False] = False
    continue_watch: tuple[ActivationRequirement, ...]
    release_requirements: tuple[ActivationRequirement, ...]


class PlanActivation(UnactivatedModel):
    schema_version: Literal[1] = 1
    state: Literal["unactivated"] = "unactivated"
    execution_authorized: Literal[False] = False
    selected_candidate: CandidateSelection
    source_binding: ActivationSources
    selection_audit: SelectionAudit
    sides: tuple[SideActivation, SideActivation]
    unknown_factors: tuple[ActivationUnknown, ...]
    recheck_requirements: tuple[ActivationRequirement, ...]
