"""临时完整原生发布与显式合成行情，不计任何实际PAPER成交。"""

import shutil
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from typing import cast
from unittest.mock import patch
from uuid import uuid4

import pytest

from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.forecast.base_rate_models import HourlyCandle
from packages.core_v3.forecast.plan_models import PlanBundle
from packages.core_v3.paper.account import PaperAccountStore
from packages.core_v3.paper.execution_policy import PaperExecutionPolicy
from packages.core_v3.paper.models import Symbol, canonical_bytes, digest
from packages.core_v3.reporting.snapshot import build_snapshot
from packages.core_v3.reporting.storage import ReportStore, StoredReport
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.state_machine import JsonValue, ResearchStage

from ..forecast.test_base_rate import candles
from ..reporting.test_renderer_support import stored_case
from ..research.test_long_chain_support import AS_OF, make_long_chain
from ..research.test_plan import plan_runner
from ..research.test_review_stage_support import ReviewBackend, ReviewHarness
from .test_execution_support import policy

NOW = AS_OF + timedelta(minutes=2, seconds=10)


def variable_candles() -> tuple[HourlyCandle, ...]:
    result: list[HourlyCandle] = []
    for index, old in enumerate(candles(2000)):
        opened, closed = str(100 + ((index - 1) % 16) * 2), str(100 + (index % 16) * 2)
        high, low = (opened, closed) if int(opened) > int(closed) else (closed, opened)
        result.append(
            HourlyCandle.model_validate(
                {
                    **old.model_dump(mode="python"),
                    "open": opened,
                    "high": high,
                    "low": low,
                    "close": closed,
                    "raw": (old.raw[0], opened, high, low, closed, *old.raw[5:]),
                }
            )
        )
    return tuple(result)


@dataclass
class OrderEnvironment:
    accounts: PaperAccountStore
    artifacts: ArtifactStore
    reports: ReportStore
    report: StoredReport
    plan: PlanBundle
    clock: datetime
    instrument_id: str
    policy_id: str
    reference_id: str
    policy: PaperExecutionPolicy

    def now(self) -> datetime:
        return self.clock

    def command(self, **updates: object) -> dict[str, object]:
        return {
            "order_id": str(uuid4()),
            "command_id": str(uuid4()),
            "account_id": "paper",
            "report_id": self.report.record.report_id,
            "plan_sha256": digest(self.plan.model_dump(mode="json")),
            "side": self.plan.selected_side,
            "kind": "market",
            "requested_contracts": "1",
            "leverage": "1",
            "paper_confirmed": True,
            "reduce_only": False,
            "position_id": None,
            "limit_price": None,
            "trigger_price": None,
            "trigger_operator": None,
            "expires_at": self.plan.target_end,
            "instrument_observation_id": self.instrument_id,
            "policy_observation_id": self.policy_id,
            "reference_observation_id": self.reference_id,
            "mark_observation_ids": {},
            "oco_group_id": None,
            **updates,
        }


def put_bar(
    env: OrderEnvironment,
    opened: datetime,
    price: str = "100",
    *,
    prices: tuple[str, str, str, str] | None = None,
) -> str:
    from datetime import UTC

    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    stamp = str((opened - epoch) // timedelta(milliseconds=1))
    raw: dict[str, JsonValue] = {
        "code": "0",
        "data": [[stamp, *(prices or (price, price, price, price)), "1", "1", "1", "1"]],
        "synthetic": True,
    }
    return env.artifacts.put(
        canonical_bytes(raw),
        source_id="synthetic:paper-bar:" + digest(raw),
        source_uri="https://www.okx.com/api/v5/market/history-candles?instId=BTC-USDT-SWAP&bar=1m&limit=1",
        known_at=opened + timedelta(minutes=1, seconds=2),
        media_type="application/json",
    ).observation_id


def _put_instrument(artifacts: ArtifactStore) -> str:
    raw: dict[str, JsonValue] = {
        "code": "0",
        "synthetic": True,
        "data": [
            {
                "instType": "SWAP",
                "instId": "BTC-USDT-SWAP",
                "uly": "BTC-USDT",
                "ctType": "linear",
                "settleCcy": "USDT",
                "ctValCcy": "BTC",
                "state": "live",
                "ctVal": "0.01",
                "ctMult": "1",
                "tickSz": "0.1",
                "lotSz": "0.01",
                "minSz": "0.01",
            }
        ],
    }
    instrument = artifacts.put(
        canonical_bytes(raw),
        source_id="synthetic:instrument",
        source_uri="https://www.okx.com/api/v5/public/instruments?instType=SWAP&instId=BTC-USDT-SWAP",
        known_at=AS_OF,
        media_type="application/json",
    )
    return instrument.observation_id


@pytest.fixture(scope="session")
async def order_template(tmp_path_factory: pytest.TempPathFactory) -> OrderEnvironment:
    tmp_path = tmp_path_factory.mktemp("synthetic-native-order-template")
    db = tmp_path / "paper.sqlite3"
    features, cassette = FeatureStore(db), CassetteStore(db, tmp_path / "cassettes")
    chain = await make_long_chain(
        features, db, tmp_path, cassette, horizon="4h", hourly_candles=variable_candles()
    )
    await chain.runner.run_until("r1", ResearchStage.FORECAST)
    await plan_runner(chain.env, tmp_path).run_until("r1", ResearchStage.PLAN)
    with patch(
        "packages.core_v3.research.stage_publish.build_snapshot",
        new=partial(build_snapshot, clock=lambda: AS_OF + timedelta(seconds=30)),
    ):
        report = await stored_case(ReviewHarness(chain, ReviewBackend(), tmp_path), tmp_path)
    plan = PlanBundle.model_validate_json(
        canonical_bytes(report.snapshot.body.run.checkpoint["plan"])
    )
    assert plan.selected_side == "long" and plan.schema_version == 4
    artifacts, reports = chain.env.artifacts, ReportStore(db, tmp_path / "html-reports")
    accounts = PaperAccountStore(db, clock=lambda: AS_OF)
    accounts.create_account("paper", command_id="synthetic:create")
    instrument_id = _put_instrument(artifacts)
    execution_policy = policy()
    frozen = artifacts.put(
        canonical_bytes(execution_policy.model_dump(mode="json")),
        source_id="paper-execution-policy:" + execution_policy.sha256,
        source_uri="paper-policy://execution/" + execution_policy.policy_id,
        known_at=execution_policy.configured_at,
        media_type="application/json",
    )
    env = OrderEnvironment(
        accounts,
        artifacts,
        reports,
        report,
        plan,
        NOW,
        instrument_id,
        frozen.observation_id,
        "",
        execution_policy,
    )
    env.reference_id = put_bar(env, NOW.replace(second=0, microsecond=0) - timedelta(minutes=1))
    features.close()
    return env


@pytest.fixture
def order_environment(order_template: OrderEnvironment, tmp_path: Path) -> OrderEnvironment:
    original = order_template
    database = tmp_path / "paper.sqlite3"
    with closing(
        sqlite3.connect(original.accounts.db_path.as_uri() + "?mode=ro", uri=True)
    ) as source:
        with closing(sqlite3.connect(database)) as target:
            source.backup(target)
    shutil.copytree(original.artifacts.directory, tmp_path / "originals")
    shutil.copytree(original.reports.directory, tmp_path / "html-reports")
    return OrderEnvironment(
        PaperAccountStore(database, clock=lambda: AS_OF),
        ArtifactStore(database, tmp_path / "originals"),
        ReportStore(database, tmp_path / "html-reports"),
        original.report,
        original.plan,
        NOW,
        original.instrument_id,
        original.policy_id,
        original.reference_id,
        original.policy,
    )


def symbol() -> Symbol:
    return cast(Symbol, "BTC-USDT-PERP")
