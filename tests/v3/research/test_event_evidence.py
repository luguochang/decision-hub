"""首个事件证据槽先存原答，再校验逐字引文和冻结来源。"""

from datetime import timedelta
from pathlib import Path

from packages.core_v3.forecast.event_family import load_cpi_pack
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.event_freeze import EventInputFreezer
from packages.core_v3.research.event_research_inputs import (
    EventPrepareStage,
    archive_event_configuration,
)
from packages.core_v3.research.event_research_models import EventResearchConfiguration
from packages.core_v3.research.model_turn import ModelTurnExecutor
from packages.core_v3.research.runner import ResearchRunner
from packages.core_v3.research.session_log import SessionLogStore
from packages.core_v3.research.state_machine import ResearchStage
from tests.v3.research.test_event_research_backend import EventBackend
from tests.v3.research.test_event_research_support import AT, CUTOFF, WRITTEN, environment


async def test_event_evidence_is_bound_to_actual_native_originals_and_quotes(
    tmp_path: Path,
) -> None:
    from packages.core_v3.research.event_research_models import EventResearchServices
    from packages.core_v3.research.event_research_turns import (
        EventEvidenceStage,
        verify_event_evidence,
    )

    env = environment(tmp_path)
    config = EventResearchConfiguration.model_validate(
        {
            "configured_at": AT + timedelta(hours=2),
            "pack": load_cpi_pack(),
            "axis_bindings": {
                "cpi_headline_mom": "us.cpi.headline.mom",
                "cpi_core_mom": "us.cpi.core.mom",
            },
            "sources": env.sources,
            "unknowns": ("synthetic_only", "causality_unknown"),
        }
    )
    ref = archive_event_configuration(config, env.artifacts, clock=lambda: AT + timedelta(hours=2))
    cassettes, logs = (
        CassetteStore(env.artifacts.db_path, tmp_path / "cassettes"),
        SessionLogStore(env.artifacts.db_path),
    )
    backend = EventBackend(env)
    executor = ModelTurnExecutor(cassettes, logs, env.workspace, manager_factory=backend.factory)
    services = EventResearchServices(
        env.artifacts,
        env.executions,
        cassettes,
        logs,
        env.workspace,
        executor=executor,
        clock=lambda: WRITTEN,
    )
    prepare = EventPrepareStage(
        EventInputFreezer(
            env.features, env.artifacts, env.events, env.executions, clock=lambda: WRITTEN
        ),
        env.artifacts,
        env.executions,
        event_id=env.event_id,
        policy_ref=env.policy_ref,
        mapping_refs=env.mapping_refs,
        configuration_ref=ref,
        workspace_path=env.workspace,
        clock=lambda: WRITTEN,
    )
    env.runs.create_run("synthetic-event", "BTC-USDT-PERP", "4h", CUTOFF)
    runner = ResearchRunner(
        env.runs,
        {ResearchStage.PREPARE: prepare, ResearchStage.EVIDENCE: EventEvidenceStage(services)},
    )
    run = await runner.run_until("synthetic-event", ResearchStage.EVIDENCE)
    proof = await verify_event_evidence(run, services)
    assert run.stage is ResearchStage.FORECAST
    assert len(proof.record.response.items) == 4
    assert backend.calls.count("session/prompt") == 1
    calls = tuple(backend.calls)
    assert await verify_event_evidence(run, services) == proof
    assert tuple(backend.calls) == calls
