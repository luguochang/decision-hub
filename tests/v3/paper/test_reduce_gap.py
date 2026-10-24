"""明确合成短仓跳空退出；负现金如实入账，不提供新增信用或交易许可。"""

import json
import shutil
import sqlite3
from contextlib import closing
from datetime import timedelta
from decimal import Decimal
from functools import partial
from pathlib import Path
from typing import cast
from unittest.mock import patch

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.forecast.plan_models import PlanBundle
from packages.core_v3.paper.account import PaperAccountStore
from packages.core_v3.paper.models import canonical_bytes
from packages.core_v3.paper.order_models import ConfirmPaperOrder
from packages.core_v3.reporting.snapshot import build_snapshot
from packages.core_v3.reporting.storage import ReportStore
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.state_machine import JsonValue, ResearchStage
from tests.v3.paper.test_execution_support import policy
from tests.v3.paper.test_order_fills import next_bar, services
from tests.v3.paper.test_order_support import (
    NOW,
    OrderEnvironment,
    put_bar,
    variable_candles,
)
from tests.v3.reporting.test_renderer_support import stored_case
from tests.v3.research.test_forecast_support import ThreeViewBackend, make_harness
from tests.v3.research.test_long_chain_support import AS_OF, make_long_chain
from tests.v3.research.test_plan import plan_runner
from tests.v3.research.test_review_stage_support import ReviewBackend, ReviewHarness


class ShortBackend(ThreeViewBackend):
    async def rpc(
        self, method: str, request: dict[str, JsonValue], rpc_id: str
    ) -> dict[str, JsonValue]:
        reply = await super().rpc(method, request, rpc_id)
        if method == "session/prompt":
            history = self.history[cast(str, request["sessionId"])]
            event = cast(dict[str, JsonValue], history[-2]["event"])
            data = cast(dict[str, JsonValue], event["data"])
            data["message"] = {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(
                            {
                                "probabilities": {"up": 0.15, "down": 0.7, "neutral": 0.15},
                                "adjustment_reason": "明确合成short，不是实际模型或行情",
                                "evidence_source_ids": ["synthetic:0"],
                            }
                        ),
                    }
                ]
            }
        return reply


def put_instrument(artifacts: ArtifactStore) -> str:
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
    return artifacts.put(
        canonical_bytes(raw),
        source_id="synthetic:reduce-gap:instrument",
        source_uri="https://www.okx.com/api/v5/public/instruments?instType=SWAP&instId=BTC-USDT-SWAP",
        known_at=AS_OF,
        media_type="application/json",
    ).observation_id


@pytest.fixture(scope="module")
async def short_template(tmp_path_factory: pytest.TempPathFactory) -> OrderEnvironment:
    root = tmp_path_factory.mktemp("synthetic-short-gap")
    db = root / "paper.sqlite3"
    features, cassettes = FeatureStore(db), CassetteStore(db, root / "cassettes")
    first = await make_long_chain(
        features, db, root, cassettes, horizon="4h", hourly_candles=variable_candles()
    )
    chain = make_harness(first.env, root, ShortBackend())
    await chain.runner.run_until("r1", ResearchStage.FORECAST)
    await plan_runner(chain.env, root).run_until("r1", ResearchStage.PLAN)
    with patch(
        "packages.core_v3.research.stage_publish.build_snapshot",
        new=partial(build_snapshot, clock=lambda: AS_OF + timedelta(seconds=30)),
    ):
        stored = await stored_case(ReviewHarness(chain, ReviewBackend(), root), root)
    plan = PlanBundle.model_validate_json(
        canonical_bytes(stored.snapshot.body.run.checkpoint["plan"])
    )
    assert plan.selected_side == "short" and plan.schema_version == 4
    accounts = PaperAccountStore(db, clock=lambda: AS_OF)
    accounts.create_account("paper", command_id="synthetic:reduce-gap:create")
    frozen = policy()
    original = chain.env.artifacts.put(
        canonical_bytes(frozen.model_dump(mode="json")),
        source_id="paper-execution-policy:" + frozen.sha256,
        source_uri="paper-policy://execution/" + frozen.policy_id,
        known_at=frozen.configured_at,
        media_type="application/json",
    )
    env = OrderEnvironment(
        accounts,
        chain.env.artifacts,
        ReportStore(db, root / "html-reports"),
        stored,
        plan,
        NOW,
        put_instrument(chain.env.artifacts),
        original.observation_id,
        "",
        frozen,
    )
    env.reference_id = put_bar(env, NOW.replace(second=0, microsecond=0) - timedelta(minutes=1))
    features.close()
    return env


@pytest.fixture
def short_environment(short_template: OrderEnvironment, tmp_path: Path) -> OrderEnvironment:
    db = tmp_path / "paper.sqlite3"
    with closing(
        sqlite3.connect(short_template.accounts.db_path.as_uri() + "?mode=ro", uri=True)
    ) as original:
        with closing(sqlite3.connect(db)) as copied:
            original.backup(copied)
    shutil.copytree(short_template.artifacts.directory, tmp_path / "originals")
    shutil.copytree(short_template.reports.directory, tmp_path / "html-reports")
    return OrderEnvironment(
        PaperAccountStore(db),
        ArtifactStore(db, tmp_path / "originals"),
        ReportStore(db, tmp_path / "html-reports"),
        short_template.report,
        short_template.plan,
        NOW,
        short_template.instrument_id,
        short_template.policy_id,
        short_template.reference_id,
        short_template.policy,
    )


def open_short(env: OrderEnvironment) -> tuple[str, str]:
    service, executor = services(env)
    opening = service.confirm(
        ConfirmPaperOrder.model_validate(env.command(requested_contracts="9000"))
    )
    ref, opened = next_bar(env, "100")
    entry = executor.apply(
        executor.observe(
            opening.order_id, account_id="paper", bar_observation_id=ref, open_at=opened
        )
    )
    assert entry.fill is not None and entry.fill.fee == "4.5"
    return entry.order.frozen.position_id, ref


def close_short(env: OrderEnvironment, *, confirm_after_gap: bool) -> None:
    service, executor = services(env)
    position_id, reference = open_short(env)
    env.reference_id = reference
    other = service.confirm(
        ConfirmPaperOrder.model_validate(
            env.command(
                requested_contracts="1",
                kind="limit",
                limit_price="5000",
                mark_observation_ids={position_id: reference},
            )
        )
    )
    if confirm_after_gap:
        reference, _ = next_bar(env, "250")
        env.reference_id = reference
    exiting = service.confirm(
        ConfirmPaperOrder.model_validate(
            env.command(
                requested_contracts="9000",
                reduce_only=True,
                position_id=position_id,
                mark_observation_ids={position_id: reference},
            )
        )
    )
    reference, opened = next_bar(env, "250")
    before_fill = env.accounts.get_account("paper")
    assert before_fill is not None and before_fill.wallet_balance == "9995.5"
    candidate = executor.observe(
        exiting.order_id,
        account_id="paper",
        bar_observation_id=reference,
        open_at=opened,
        mark_observation_ids={position_id: reference},
    )
    result = executor.apply(candidate)
    assert result.fill is not None and result.fill.realized_pnl == "-13500"
    assert result.fill.fee == "11.25" and result.fill.quantity_base == "90"
    assert (
        executor.apply(candidate) == result
        and len(executor.fills(exiting.order_id, account_id="paper")) == 1
    )
    env.reference_id = reference
    restored = PaperAccountStore(env.accounts.db_path)
    account = restored.get_account("paper")
    assert account is not None and account.wallet_balance == "-3515.75"
    assert account.order_margin == other.reserved == "1.0005"
    assert restored.positions("paper") == ()
    closed = restored.get_position("paper", position_id)
    assert closed.status == "closed" and closed.quantity_base == closed.initial_margin == "0"
    assert closed.realized_pnl == "-13500" and closed.fees_paid == "15.75"
    assert sum((Decimal(e.cash_delta) for e in restored.ledger("paper")), Decimal("0")) == Decimal(
        "-3515.75"
    )
    assert restored.ledger("paper")[-1].cash_delta == "-13511.25"


@pytest.mark.parametrize("confirm_after_gap", [False, True])
def test_insolvent_strict_reduce_records_loss_preserves_other_reserve_and_restarts_closed(
    short_environment: OrderEnvironment, confirm_after_gap: bool
) -> None:
    env = short_environment
    close_short(env, confirm_after_gap=confirm_after_gap)
    service, _ = services(env)
    valuation = env.accounts.value_account("paper", {}, as_of=env.clock)
    assert valuation.equity == "-3515.75" and valuation.available == "-3516.7505"
    before = env.accounts.get_account("paper")
    ledger = env.accounts.ledger("paper")
    with pytest.raises(CoreError) as error:
        service.confirm(ConfirmPaperOrder.model_validate(env.command(requested_contracts="1")))
    assert error.value.code is ErrorCode.PAPER_INSUFFICIENT_EQUITY
    assert env.accounts.get_account("paper") == before
    assert env.accounts.ledger("paper") == ledger
    assert env.accounts.positions("paper") == ()
