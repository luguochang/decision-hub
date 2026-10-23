"""FORECAST 只有三个原生成功观点聚合后才进入 PLAN。"""

import json
from typing import cast

from packages.core_v3.research.state_machine import JsonValue, ResearchStage

from .test_forecast_support import ForecastHarness
from .test_forecast_support import forecast_environment as forecast_environment
from .test_forecast_support import forecast_stage as forecast_stage


async def test_three_independent_sessions_share_frozen_inputs_without_other_view_outputs(
    forecast_stage: ForecastHarness,
) -> None:
    value = forecast_stage
    run = await value.runner.run_until("r1", ResearchStage.FORECAST)
    assert run.stage is ResearchStage.PLAN
    forecast = cast(dict[str, JsonValue], run.checkpoint["forecast"])
    assert forecast["probabilities"] == {"up": 0.5, "down": 0.25, "neutral": 0.25}
    assert forecast["calibration_label"] == "研究估计，未校准"
    views = cast(dict[str, JsonValue], run.checkpoint["forecast_views"])
    assert set(views) == {"macro", "flows", "price"}
    sessions = {
        cast(str, cast(dict[str, JsonValue], view)["session_id"]) for view in views.values()
    }
    assert len(sessions) == 3 and len(value.backend.prompts) == 3
    assert len(value.adjuster.inputs) == 3 and all(
        item is value.adjuster.inputs[0] for item in value.adjuster.inputs
    )
    frozen_manifests: list[JsonValue] = []
    for prompt in value.backend.prompts:
        content = cast(list[dict[str, JsonValue]], prompt["content"])
        text = cast(str, content[0]["text"])
        assert "synthetic-view-answer-" not in text
        assert "synthetic:hour:" not in text and '"samples"' not in text
        materials = json.loads(text.rsplit("\n", 1)[-1])
        assert len(materials["evidence"]) == 4
    turns = cast(dict[str, JsonValue], run.checkpoint["model_turns"])
    for slot in ("forecast:macro", "forecast:flows", "forecast:price"):
        manifest = cast(
            dict[str, JsonValue], cast(dict[str, JsonValue], turns[slot])["input_manifest"]
        )
        frozen_manifests.append(manifest["forecast_inputs"])
    assert frozen_manifests[0] == frozen_manifests[1] == frozen_manifests[2]
