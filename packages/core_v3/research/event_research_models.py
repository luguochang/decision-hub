"""事前事件研究的配置/冻结身份；原件验证不升级数学或交易许可。"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, field_validator, model_validator

from packages.core_v3.feature_store.consensus_models import digest, utc
from packages.core_v3.forecast.causal_graph_models import (
    EvidenceReference,
    Sha256,
    UnverifiedEventModel,
)
from packages.core_v3.forecast.event_family import CpiPack, EventDirectionTarget, load_cpi_pack
from packages.core_v3.forecast.event_scenario_models import PreEventFreeze
from packages.core_v3.forecast.event_probability_models import EventProbabilityView
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.event_input_proof import EventReference
from packages.core_v3.research.evidence_models import EvidenceResponse
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.model_turn import ModelTurnExecutor
from packages.core_v3.research.session_log import SessionLogStore
from packages.core_v3.research.state_machine import JsonValue, ResearchStage


class EventResearchRef(UnverifiedEventModel):
    kind: Literal["configuration", "inputs"]
    artifact_observation_id: Sha256
    sha256: Sha256


class EventResearchConfiguration(UnverifiedEventModel):
    schema_version: Literal[1] = 1
    configured_at: datetime
    pack: CpiPack
    axis_bindings: dict[str, str]
    sources: tuple[EvidenceReference, ...] = Field(min_length=1)
    unknowns: tuple[str, ...] = Field(min_length=1)
    math_policy: Literal["joint_medoid_v1"] = "joint_medoid_v1"
    target_policy: Literal["release_last_completed_1m_close_v1"] = (
        "release_last_completed_1m_close_v1"
    )
    prompt_policy: Literal["event_pre_v1"] = "event_pre_v1"

    @field_validator("configured_at")
    @classmethod
    def actual_clock(cls, value: datetime) -> datetime:
        return utc(value)

    @model_validator(mode="after")
    def exact_configuration(self) -> Self:
        if (
            self.pack != load_cpi_pack()
            or set(self.axis_bindings) != set(self.pack.metric_ids)
            or len(set(self.axis_bindings.values())) != 2
            or any(not value.startswith("us.cpi.") for value in self.axis_bindings.values())
            or len({item.source_id for item in self.sources}) != len(self.sources)
            or any(not item.strip() or item != item.strip() for item in self.unknowns)
        ):
            raise ValueError("事件配置必须精确绑定已声明两轴、来源和未知，不改写模板。")
        return self


class EventResearchManifest(UnverifiedEventModel):
    schema_version: Literal[1] = 1
    kind: Literal["event_pre"] = "event_pre"
    run_id: str
    pre_ref: EventReference
    configuration_ref: EventResearchRef
    prepare_attempt_id: str
    archive_written_at: datetime
    target: EventDirectionTarget
    workspace_path: str
    preset: str
    pack_sha256: Sha256
    source_ids: tuple[str, ...]

    @field_validator("archive_written_at")
    @classmethod
    def written_clock(cls, value: datetime) -> datetime:
        return utc(value)

    @model_validator(mode="after")
    def timeline(self) -> Self:
        if not self.target.pre_cutoff <= self.archive_written_at < self.target.scheduled_at:
            raise ValueError("事件研究输入必须在真实cutoff之后、公布前归档。")
        return self


@dataclass(frozen=True)
class VerifiedEventResearchInputs:
    manifest: EventResearchManifest
    pre: PreEventFreeze
    configuration: EventResearchConfiguration
    source_texts: dict[str, str]

    @property
    def input_sha256(self) -> str:
        return digest(self.manifest.model_dump(mode="json", warnings="error"))


@dataclass(frozen=True)
class EventResearchServices:
    artifacts: ArtifactStore
    executions: ExecutionStore
    cassettes: CassetteStore
    session_logs: SessionLogStore
    workspace_path: Path
    executor: ModelTurnExecutor | None = None
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    preset: str = "decision-hub-v3"


class EventTurnData(UnverifiedEventModel):
    run_id: str
    stage: ResearchStage
    slot: str
    attempt_id: str
    input_sha256: Sha256
    cassette_id: str
    session_id: str
    request_id: str
    turn: int = Field(ge=0, strict=True)
    end_seq: int = Field(ge=0, strict=True)
    original_response: dict[str, JsonValue]


class EventEvidenceRecord(UnverifiedEventModel):
    schema_version: Literal[1] = 1
    turn: EventTurnData
    response: EvidenceResponse


class EventForecastResponse(UnverifiedEventModel):
    view: EventProbabilityView
    rationale: str = Field(min_length=1)
    scenario_reasons: dict[str, str]
    causal_limitations: tuple[str, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def complete_explanations(self) -> Self:
        if (
            set(self.scenario_reasons) != {item.scenario_id for item in self.view.scenarios}
            or any(not value.strip() for value in self.scenario_reasons.values())
            or not self.rationale.strip()
            or any(not value.strip() for value in self.causal_limitations)
        ):
            raise ValueError("条件概率要保全逐情景假设与因果未知说明。")
        return self


class EventForecastRecord(UnverifiedEventModel):
    schema_version: Literal[1] = 1
    turn: EventTurnData
    response: EventForecastResponse
