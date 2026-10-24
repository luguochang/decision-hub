"""纯事件模型只声明证据，真实来源及执行许可留给独立原件验证器。"""

from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import Field, field_validator, model_validator

from packages.core_v3.feature_store.release_models import numeric_text
from packages.core_v3.forecast.base_rate_models import BaseRateModel, utc

type Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class UnverifiedEventModel(BaseRateModel):
    @field_validator(
        "calibrated",
        "execution_authorized",
        "price_trigger_authorizes",
        "causal_established",
        mode="before",
        check_fields=False,
    )
    @classmethod
    def never_permission(cls, value: object) -> Literal[False]:
        if type(value) is not bool or value is not False:
            raise ValueError("纯事件模型没有来源核验或执行许可，不能用数字或true替代false。")
        return False

    @field_validator(
        "known_at",
        "event_time",
        "cutoff",
        "scheduled_at",
        "pre_cutoff",
        "baseline_start",
        "baseline_end",
        "after_start",
        "after_end",
        "reference_open_at",
        "reference_close_at",
        "target_end",
        "coverage_start",
        "coverage_end",
        mode="after",
        check_fields=False,
    )
    @classmethod
    def actual_utc(cls, value: datetime | None) -> datetime | None:
        return None if value is None else utc(value)


class EvidenceReference(UnverifiedEventModel):
    observation_id: Sha256
    content_sha256: Sha256
    source_id: str = Field(min_length=1)
    known_at: datetime
    source_kind: Literal["primary", "secondary", "synthetic"]
    verification: Literal["unverified"] = "unverified"

    @field_validator("source_id")
    @classmethod
    def exact_source_identity(cls, value: str) -> str:
        if not value.strip() or value != value.strip():
            raise ValueError("来源身份必须非空且规范。")
        return value


class CausalNodeDefinition(UnverifiedEventModel):
    node_id: str = Field(min_length=1)
    fields: tuple[str, ...] = Field(min_length=1)
    unit: str = Field(min_length=1)
    difference_unit: str = Field(min_length=1)
    hypothesis: str = Field(min_length=1)
    value_domain: Literal["finite", "positive"] = "finite"

    @model_validator(mode="after")
    def unique_fields(self) -> Self:
        if len(set(self.fields)) != len(self.fields) or any(not key for key in self.fields):
            raise ValueError("节点字段必须唯一且非空。")
        return self


class CausalEdge(UnverifiedEventModel):
    source: str = Field(min_length=1)
    target: str = Field(min_length=1)
    mechanism: str = Field(min_length=1)
    primary_refs: tuple[EvidenceReference, ...] = ()
    evidence_kind: Literal["hypothesis"] = "hypothesis"
    coefficient: None = None


class CausalTemplate(UnverifiedEventModel):
    schema_version: Literal[1] = 1
    template_id: str = Field(min_length=1)
    version: int = Field(ge=1, strict=True)
    known_at: datetime | None = None
    primary_refs: tuple[EvidenceReference, ...] = ()
    nodes: tuple[CausalNodeDefinition, ...] = Field(min_length=1)
    edges: tuple[CausalEdge, ...]
    causal_established: Literal[False] = False

    @model_validator(mode="after")
    def directed_acyclic(self) -> Self:
        ids = {node.node_id for node in self.nodes}
        keys = {(edge.source, edge.target) for edge in self.edges}
        if len(ids) != len(self.nodes) or len(keys) != len(self.edges):
            raise ValueError("因果模板节点与边不能重复。")
        if any(a not in ids or b not in ids or a == b for a, b in keys):
            raise ValueError("模板边必须连接不同的已声明节点。")
        remaining = set(ids)
        while remaining:
            roots = {
                key for key in remaining if not any(b == key and a in remaining for a, b in keys)
            }
            if not roots:
                raise ValueError("因果模板不能含环。")
            remaining.difference_update(roots)
        return self


class NodeObservationPolicy(UnverifiedEventModel):
    node_id: str = Field(min_length=1)
    known_at: datetime
    unit: str = Field(min_length=1)
    source_ids: tuple[str, ...] = Field(min_length=1)
    baseline_start: datetime
    baseline_end: datetime
    after_start: datetime
    after_end: datetime
    freshness_seconds: int = Field(gt=0, strict=True)

    @model_validator(mode="after")
    def ordered_windows(self) -> Self:
        if not self.baseline_start <= self.baseline_end <= self.after_start <= self.after_end:
            raise ValueError("事前基准和事后观察窗口必须有序。")
        if len(set(self.source_ids)) != len(self.source_ids) or any(
            not key.strip() or key != key.strip() for key in self.source_ids
        ):
            raise ValueError("来源适用范围必须明确且不重复。")
        return self


class CausalObservation(UnverifiedEventModel):
    node_id: str = Field(min_length=1)
    role: Literal["baseline", "after"]
    unit: str = Field(min_length=1)
    values: dict[str, str]
    event_time: datetime
    known_at: datetime
    coverage_start: datetime
    coverage_end: datetime
    reference: EvidenceReference

    @field_validator("values")
    @classmethod
    def finite_values(cls, value: dict[str, str]) -> dict[str, str]:
        if not value or any(not key for key in value):
            raise ValueError("节点必须保留明确的原始数值字段。")
        return {key: numeric_text(item) for key, item in value.items()}

    @model_validator(mode="after")
    def observation_clock(self) -> Self:
        if (
            not self.coverage_start <= self.event_time <= self.coverage_end <= self.known_at
            or self.reference.known_at != self.known_at
        ):
            raise ValueError("观察覆盖、真实收取与引用时钟不一致。")
        return self


class CausalNodeAssessment(UnverifiedEventModel):
    node_id: str
    status: Literal["unknown", "observed_unverified"]
    differences: dict[str, str] | None
    difference_unit: str
    hypothesis: str
    reasons: tuple[str, ...]
    observation_ids: tuple[Sha256, ...]


class CausalEdgeAssessment(UnverifiedEventModel):
    source: str
    target: str
    mechanism: str
    state: Literal["unknown"] = "unknown"
    evidence_kind: Literal["hypothesis"] = "hypothesis"
    coefficient: None = None
    causal_established: Literal[False] = False


class CausalMath(UnverifiedEventModel):
    nodes: tuple[CausalNodeAssessment, ...]
    edges: tuple[CausalEdgeAssessment, ...]
    state: Literal["hold"] = "hold"
    causal_established: Literal[False] = False
    reasons: tuple[str, ...]


class CausalAssessment(CausalMath):
    schema_version: Literal[1] = 1
    template: CausalTemplate
    observations: tuple[CausalObservation, ...]
    policies: tuple[NodeObservationPolicy, ...]
    cutoff: datetime

    @model_validator(mode="after")
    def derived_fields(self) -> Self:
        from packages.core_v3.forecast.causal_graph import assess_graph_values

        expected = assess_graph_values(
            self.template, self.observations, self.policies, cutoff=self.cutoff
        )
        actual = CausalMath.model_validate(
            self.model_dump(
                mode="python",
                warnings="error",
                exclude={"template", "observations", "policies", "cutoff", "schema_version"},
            )
        )
        if expected != actual:
            raise ValueError("节点观察与因果状态必须按原始声明重算。")
        return self
