"""六阶段共用存储与连接；准备阶段纯计算先于任何模型请求。"""

from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import TypedDict

import httpx

from apps.worker_v3.market_prepare import MarketPrepareStage
from apps.worker_v3.public_inputs import PublicInputCollector
from apps.worker_v3.research_scheduler import ResearchScheduler
from apps.worker_v3.runtime_config import RuntimeConfig
from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.forecast.llm_adjuster import LlmAdjuster
from packages.core_v3.forecast.plan_cost_models import PaperCostPolicy
from packages.core_v3.reporting.storage import ReportStore
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.dsh_session import DshSessionManager
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.model_turn import ModelTurnExecutor
from packages.core_v3.research.request_queue import RequestStore
from packages.core_v3.research.reviewer import IndependentReviewer
from packages.core_v3.research.runner import ResearchRunner
from packages.core_v3.research.runner_types import StageHandler
from packages.core_v3.research.session_log import SessionLogStore
from packages.core_v3.research.stage_evidence import EvidenceStage
from packages.core_v3.research.stage_forecast import ForecastStage
from packages.core_v3.research.stage_plan import PlanStage
from packages.core_v3.research.stage_publish import PublishStage
from packages.core_v3.research.stage_review import ReviewStage
from packages.core_v3.research.state_machine import ResearchStage, ResearchStore


class StageOptions(TypedDict):
    workspace_path: Path
    preset: str
    session_logs: SessionLogStore


def _handlers(
    config: RuntimeConfig,
    features: FeatureStore,
    manager: DshSessionManager,
    policy: PaperCostPolicy,
    artifacts: ArtifactStore,
    cassettes: CassetteStore,
    logs: SessionLogStore,
    executions: ExecutionStore,
    reports: ReportStore,
    executor: ModelTurnExecutor,
) -> dict[ResearchStage, StageHandler]:
    shared: StageOptions = {
        "workspace_path": config.workspace_path,
        "preset": config.preset,
        "session_logs": logs,
    }
    return {
        ResearchStage.PREPARE: MarketPrepareStage(features, artifacts, policy),
        ResearchStage.EVIDENCE: EvidenceStage(
            manager, features, artifacts, logs, cassettes, config.workspace_path, config.preset
        ),
        ResearchStage.FORECAST: ForecastStage(
            features, artifacts, cassettes, executions, LlmAdjuster(executor), session_logs=logs
        ),
        ResearchStage.PLAN: PlanStage(features, artifacts, cassettes, executions, **shared),
        ResearchStage.REVIEW: ReviewStage(
            features, artifacts, cassettes, executions, IndependentReviewer(executor), **shared
        ),
        ResearchStage.PUBLISH: PublishStage(
            features, artifacts, cassettes, executions, reports, **shared
        ),
    }


def configured_scheduler(
    config: RuntimeConfig,
    features: FeatureStore,
    manager: DshSessionManager,
    policy: PaperCostPolicy,
    transport_factory: Callable[[], httpx.BaseTransport],
    clock: Callable[[], datetime],
) -> ResearchScheduler:
    root = config.db_path.parent
    runs = ResearchStore(config.db_path)
    artifacts = ArtifactStore(config.db_path, root / "artifacts")
    cassettes = CassetteStore(config.db_path, root / "cassettes")
    logs = SessionLogStore(config.db_path)
    executions = ExecutionStore(runs)
    reports = ReportStore(config.db_path, config.reports_directory)

    async def get_manager() -> DshSessionManager:
        return manager

    executor = ModelTurnExecutor(
        cassettes, logs, config.workspace_path, manager_factory=get_manager, preset=config.preset
    )
    handlers = _handlers(
        config, features, manager, policy, artifacts, cassettes, logs, executions, reports, executor
    )
    return ResearchScheduler(
        RequestStore(config.db_path),
        runs,
        runner=ResearchRunner(runs, handlers),
        prepare_inputs=PublicInputCollector(
            features, artifacts, cassettes, transport_factory, clock
        ),
        clock=clock,
    )
