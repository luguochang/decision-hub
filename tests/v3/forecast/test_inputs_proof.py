"""上游录制字节与日志链损坏时，预测加载器不能退化为只信业务JSON。"""

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import cast

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.inputs import load_forecast_inputs
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.state_machine import JsonValue

from .test_inputs import ForecastEnvironment
from .test_inputs import forecast_environment as forecast_environment


async def test_real_semantic_cassette_original_is_required_even_with_plausible_bundle(
    forecast_environment: ForecastEnvironment,
) -> None:
    env = forecast_environment
    execution = cast(dict[str, JsonValue], env.run.checkpoint["evidence_execution"])
    channel = cast(str, execution["cassette_id"]) + ":dsh-outcomes"
    with closing(sqlite3.connect(env.runs.db_path)) as db:
        row = db.execute(
            "SELECT content_sha256 FROM cassettes WHERE cassette_id=?", (channel,)
        ).fetchone()
    assert row is not None
    (env.cassettes.directory / f"{row[0]}.json").write_bytes(b"synthetic corrupted native outcome")
    with pytest.raises(CoreError) as caught:
        await load_forecast_inputs(
            env.run, env.features, env.artifacts, env.cassettes, env.executions
        )
    assert caught.value.code is ErrorCode.REPLAY_MISMATCH


async def test_optional_log_check_verifies_immutable_chain_instead_of_trusting_the_rows(
    forecast_environment: ForecastEnvironment,
) -> None:
    env = forecast_environment
    with closing(sqlite3.connect(env.runs.db_path)) as db, db:
        db.execute("DROP TRIGGER session_log_entries_reject_update")
        db.execute("UPDATE session_log_entries SET prefix_hash=? WHERE sequence=0", ("0" * 64,))
    with pytest.raises(CoreError) as caught:
        await load_forecast_inputs(
            env.run,
            env.features,
            env.artifacts,
            env.cassettes,
            env.executions,
            session_logs=env.logs,
        )
    assert caught.value.code is ErrorCode.REPLAY_MISMATCH


async def test_different_store_database_is_rejected_before_loading_any_business_input(
    forecast_environment: ForecastEnvironment,
    tmp_path: Path,
) -> None:
    env = forecast_environment
    other = ArtifactStore(tmp_path / "other.sqlite3", tmp_path / "other-originals")
    with pytest.raises(CoreError) as caught:
        await load_forecast_inputs(env.run, env.features, other, env.cassettes, env.executions)
    assert caught.value.context["reason"] == "forecast_store_mismatch"
