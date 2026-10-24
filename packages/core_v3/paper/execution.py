"""原件反查、候选重算和CAS落账；不采集行情，也不调用交易接口。"""

import sqlite3
from contextlib import closing
from datetime import datetime

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.paper import (
    execution_accounting,
    execution_events,
    execution_reduction,
    execution_storage,
    order_oco,
    order_storage,
    storage,
)
from packages.core_v3.paper.execution_models import PaperBar
from packages.core_v3.paper.fill_records import ExecutionResult, FrozenFillCandidate, PaperFill
from packages.core_v3.paper.instrument import validate_price, verify_instrument_observation
from packages.core_v3.paper.ledger import mismatch
from packages.core_v3.paper.models import digest, utc
from packages.core_v3.paper.order import OrderService
from packages.core_v3.paper.order_models import PaperOrder
from packages.core_v3.paper.order_sources import verify_bar, verify_policy
from packages.core_v3.paper.order_validation import reject


class OrderExecutor:
    def __init__(self, service: OrderService) -> None:
        self.service = service

    def observe(
        self,
        order_id: str,
        *,
        account_id: str,
        bar_observation_id: str,
        open_at: datetime,
        mark_observation_ids: dict[str, str] | None = None,
    ) -> FrozenFillCandidate:
        order = self.service.get(order_id, account_id=account_id)
        if order is None or order.status not in {"queued", "triggered"}:
            raise reject("paper_order_not_active")
        now = utc(self.service.clock())
        bar = self._originals(order, bar_observation_id, open_at, now)
        with closing(storage.connect(self.service.db_path)) as db:
            decision = order_oco.decide(db, order, bar, now)
        candidate = FrozenFillCandidate(
            candidate_id="0" * 64,
            order_id=order_id,
            account_id=account_id,
            expected_version=order.version,
            as_of=now,
            bar_observation_id=bar_observation_id,
            open_at=open_at,
            mark_observation_ids={} if mark_observation_ids is None else mark_observation_ids,
            decision=decision,
        )
        return candidate.model_copy(
            update={
                "candidate_id": digest(candidate.model_dump(mode="json", exclude={"candidate_id"}))
            }
        )

    def _originals(
        self, order: PaperOrder, observation: str, opened: datetime, now: datetime
    ) -> PaperBar:
        command = order.frozen.command
        instrument = verify_instrument_observation(
            self.service.artifacts,
            observation_id=command.instrument_observation_id,
            symbol=order.frozen.instrument.instrument.symbol,
            as_of=order.frozen.confirmed_at,
        )
        policy = verify_policy(
            self.service.artifacts, command.policy_observation_id, as_of=order.frozen.confirmed_at
        )
        if instrument != order.frozen.instrument or policy != order.frozen.policy:
            raise mismatch("frozen_order_original_changed")
        reference = verify_bar(
            self.service.artifacts,
            command.reference_observation_id,
            symbol=instrument.instrument.symbol,
            as_of=order.frozen.confirmed_at,
            open_at=order.frozen.reference.open_at,
        )
        if reference != order.frozen.reference:
            raise mismatch("frozen_order_reference_changed")
        return verify_bar(
            self.service.artifacts,
            observation,
            symbol=instrument.instrument.symbol,
            as_of=now,
            open_at=opened,
        )

    def fills(self, order_id: str, *, account_id: str) -> tuple[PaperFill, ...]:
        if self.service.get(order_id, account_id=account_id) is None:
            return ()
        with closing(storage.connect(self.service.db_path)) as db, db:
            db.execute("BEGIN")
            storage.read_account(db, account_id)
            return execution_storage.read_fills(db, order_id, account_id)

    def apply(self, supplied: FrozenFillCandidate) -> ExecutionResult:
        candidate = FrozenFillCandidate.model_validate(
            supplied.model_dump(mode="python", warnings="error")
        )
        if (
            digest(candidate.model_dump(mode="json", exclude={"candidate_id"}))
            != candidate.candidate_id
        ):
            raise mismatch("fill_candidate_changed")
        now = utc(self.service.clock())
        if candidate.as_of > now:
            raise reject("paper_candidate_future")
        with closing(storage.connect(self.service.db_path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            order = order_storage.read_order(db, candidate.order_id)
            if order is None or order.frozen.command.account_id != candidate.account_id:
                raise reject("paper_order_missing_or_foreign_account")
            bar = self._originals(order, candidate.bar_observation_id, candidate.open_at, now)
            result = execution_events.existing(db, order, candidate)
            if result is None:
                if order.version != candidate.expected_version or order.status not in {
                    "queued",
                    "triggered",
                }:
                    raise reject("paper_order_cas_conflict")
                expected = order_oco.decide(db, order, bar, candidate.as_of)
                if expected != candidate.decision or now < order.event.recorded_at:
                    raise mismatch("fill_candidate_not_derived")
                result = self._apply(db, order, candidate, bar, now)
        if result.error_code is not None:
            raise CoreError(result.error_code, "PAPER 成交已拒绝并释放该单预留。")
        return result

    def _fill(
        self,
        db: sqlite3.Connection,
        order: PaperOrder,
        candidate: FrozenFillCandidate,
        bar: PaperBar,
        now: datetime,
    ) -> PaperFill:
        price = candidate.decision.price
        if price is None:
            raise mismatch("fill_price_missing")
        try:
            validate_price(order.frozen.instrument.instrument, price)
        except ValueError:
            raise mismatch("fill_price_not_on_instrument_tick") from None
        account, quantity, margin, fee = execution_accounting.budgets(
            db, order, price, candidate.mark_observation_ids, self.service.artifacts, now
        )
        if order.frozen.command.reduce_only:
            return execution_reduction.commit_reduce(
                db,
                order,
                bar,
                candidate_id=candidate.candidate_id,
                price=price,
                rule=candidate.decision.reason,
                account=account,
                quantity=quantity,
                fee=fee,
                now=now,
            )
        return execution_accounting.commit_open(
            db,
            order,
            bar,
            candidate_id=candidate.candidate_id,
            price=price,
            rule=candidate.decision.reason,
            account=account,
            quantity=quantity,
            margin=margin,
            fee=fee,
            now=now,
        )

    def _apply(
        self,
        db: sqlite3.Connection,
        order: PaperOrder,
        candidate: FrozenFillCandidate,
        bar: PaperBar,
        now: datetime,
    ) -> ExecutionResult:
        fill, error = None, None
        if now < order.frozen.command.expires_at and candidate.decision.action == "fill":
            try:
                fill = self._fill(db, order, candidate, bar, now)
            except CoreError as failure:
                if failure.code is not ErrorCode.PAPER_INSUFFICIENT_EQUITY:
                    raise
                error = failure.code
        return execution_events.commit_event(db, order, candidate, bar, now, fill, error)
