"""联合情景是完备关系向量分区；保存p/q与精确联合质量。"""

from decimal import Decimal, localcontext
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from packages.core_v3.forecast.base_rate_models import DECIMAL_CONTEXT
from packages.core_v3.forecast.causal_graph_models import UnverifiedEventModel

type Probability6 = Annotated[str, Field(pattern=r"^(?:0\.[0-9]{6}|1\.000000)$")]
type Probability12 = Annotated[str, Field(pattern=r"^(?:0\.[0-9]{12}|1\.000000000000)$")]
type EventRole = Literal["macro", "flow", "skeptic"]
type Relation = Literal["above_consensus", "in_line_numeric", "below_consensus"]
DIRECTIONS = ("up", "down", "neutral")
ROLES: tuple[EventRole, ...] = ("macro", "flow", "skeptic")


class ProbabilityTriple(UnverifiedEventModel):
    up: Probability6
    down: Probability6
    neutral: Probability6

    @model_validator(mode="after")
    def conservation(self) -> Self:
        with localcontext(DECIMAL_CONTEXT):
            if sum((Decimal(getattr(self, key)) for key in DIRECTIONS), Decimal(0)) != 1:
                raise ValueError("每个条件方向分布必须精确守恒，不能自动归一化。")
        return self


class DirectionMass(UnverifiedEventModel):
    up: Probability12
    down: Probability12
    neutral: Probability12

    @model_validator(mode="after")
    def conservation(self) -> Self:
        with localcontext(DECIMAL_CONTEXT):
            if sum((Decimal(getattr(self, key)) for key in DIRECTIONS), Decimal(0)) != 1:
                raise ValueError("联合投影的方向质量必须精确守恒。")
        return self


class JointProbability(UnverifiedEventModel):
    scenario_id: str = Field(min_length=1)
    up: Probability12
    down: Probability12
    neutral: Probability12


class ScenarioDefinition(UnverifiedEventModel):
    scenario_id: str = Field(min_length=1)
    atoms: tuple[tuple[Relation, ...], ...] = Field(min_length=1)


class ScenarioPartition(UnverifiedEventModel):
    metric_ids: tuple[str, ...] = Field(min_length=1)
    scenarios: tuple[ScenarioDefinition, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def complete_partition(self) -> Self:
        width = len(self.metric_ids)
        atoms = tuple(atom for scenario in self.scenarios for atom in scenario.atoms)
        if (
            any(not key.strip() for key in self.metric_ids)
            or len(set(self.metric_ids)) != width
            or len({row.scenario_id for row in self.scenarios}) != len(self.scenarios)
            or any(len(atom) != width for atom in atoms)
            or len(atoms) != 3**width
            or len(set(atoms)) != len(atoms)
        ):
            raise ValueError("情景必须将每个完整关系向量恰好覆盖一次。")
        return self


class ScenarioProbability(UnverifiedEventModel):
    scenario_id: str = Field(min_length=1)
    p: Probability6
    q: ProbabilityTriple


class EventProbabilityView(UnverifiedEventModel):
    role: EventRole
    scenarios: tuple[ScenarioProbability, ...] = Field(min_length=1)
    source_ids: tuple[str, ...] = ()
    calibrated: Literal[False] = False
    basis: Literal["joint_subjective_estimate"] = "joint_subjective_estimate"
    native_proof_status: Literal["unverified"] = "unverified"

    @model_validator(mode="after")
    def scenario_mass(self) -> Self:
        with localcontext(DECIMAL_CONTEXT):
            total = sum((Decimal(row.p) for row in self.scenarios), Decimal(0))
        if total != 1 or len({row.scenario_id for row in self.scenarios}) != len(self.scenarios):
            raise ValueError("完整联合情景概率必须精确和为1且身份不重复。")
        if len(set(self.source_ids)) != len(self.source_ids) or any(
            not x.strip() or x != x.strip() for x in self.source_ids
        ):
            raise ValueError("来源声明不能空白或重复，声明不代表已核原件。")
        return self


class EventMath(UnverifiedEventModel):
    policy: Literal["joint_medoid_v1"] = "joint_medoid_v1"
    selected_role: EventRole
    scenarios: tuple[ScenarioProbability, ...]
    joint: tuple[JointProbability, ...]
    probabilities: DirectionMass
    display_probabilities: ProbabilityTriple
    shared_source_ids: tuple[str, ...]
    disagreement: Probability12
    view_independence: Literal["not_established"] = "not_established"
    native_proof_status: Literal["unverified"] = "unverified"
    calibrated: Literal[False] = False


class EventForecast(EventMath):
    schema_version: Literal[1] = 1
    partition: ScenarioPartition
    views: tuple[EventProbabilityView, ...]

    @model_validator(mode="after")
    def derived_fields(self) -> Self:
        from packages.core_v3.forecast.event_probability import summarize_event_views

        expected = summarize_event_views(self.partition, self.views)
        actual = EventMath.model_validate(
            self.model_dump(
                mode="python", warnings="error", exclude={"partition", "views", "schema_version"}
            )
        )
        if actual != expected:
            raise ValueError("事件概率推导字段必须从原始三视角联合质量重算。")
        return self
