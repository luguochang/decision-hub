"""事前研究输入有真实PREPARE owner，exact恢复不追新来源。"""

from datetime import timedelta
from pathlib import Path

from packages.core_v3.forecast.event_family import load_cpi_pack
from packages.core_v3.research.event_freeze import EventInputFreezer
from packages.core_v3.research.state_machine import ResearchStage
from tests.v3.research.test_event_research_support import AT, CUTOFF, WRITTEN, environment


async def test_event_prepare_freezes_exact_inputs_with_axis_mapping_and_real_archive_clock(
    tmp_path: Path,
) -> None:
    from packages.core_v3.research.event_research_inputs import (
        EventPrepareStage,
        archive_event_configuration,
        load_event_research_inputs,
    )
    from packages.core_v3.research.event_research_models import EventResearchConfiguration

    env = environment(tmp_path)
    configuration = EventResearchConfiguration.model_validate(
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
    ref = archive_event_configuration(
        configuration,
        env.artifacts,
        clock=lambda: AT + timedelta(hours=2),
    )
    context = env.context()
    stage = EventPrepareStage(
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
    result = await stage.execute(context)
    run = env.executions.complete(
        context.attempt_id, ResearchStage.EVIDENCE, result.checkpoint, context.run.version
    )
    loaded = load_event_research_inputs(
        run,
        env.artifacts,
        env.executions,
        expected_stage=ResearchStage.EVIDENCE,
        workspace_path=env.workspace,
    )
    assert loaded.pre.cutoff == CUTOFF
    assert loaded.manifest.archive_written_at == WRITTEN > CUTOFF
    assert loaded.manifest.target.reference_price is None
    assert loaded.manifest.target.target_end != CUTOFF + timedelta(hours=4)
    env.features.close()
    assert (
        load_event_research_inputs(
            run,
            env.artifacts,
            env.executions,
            expected_stage=ResearchStage.EVIDENCE,
            workspace_path=env.workspace,
        )
        == loaded
    )
