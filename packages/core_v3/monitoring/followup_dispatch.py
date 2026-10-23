"""只对账本地稳定请求ID；不消费研究、发送通知或改变候选激活状态。"""

import logging
import sqlite3
from uuid import uuid4

from packages.core_v3.errors import CoreError
from packages.core_v3.monitoring.models import digest, uuid_text
from packages.core_v3.monitoring.persistence import connection, decoded
from packages.core_v3.monitoring.records import ActionEvent, MonitorAction
from packages.core_v3.monitoring.storage import MonitorStore
from packages.core_v3.research.request_queue import RequestStore

logger = logging.getLogger(__name__)


class FollowupDispatcher:
    def __init__(self, store: MonitorStore, requests: RequestStore, *, owner: str | None = None):
        if store.db_path != requests.db_path:
            raise ValueError("后继研究必须对账监控的同一显式本地数据库。")
        self.store, self.requests = store, requests
        self.owner = uuid_text(str(uuid4()) if owner is None else owner)

    def _pending(self, limit: int) -> tuple[MonitorAction, ...]:
        with connection(self.store.db_path) as db:
            rows = db.execute(
                """SELECT a.* FROM monitor_outbox a
                JOIN monitor_outbox_events e ON e.action_id=a.action_id
                WHERE a.kind='followup' AND e.sequence=(SELECT MAX(sequence)
                    FROM monitor_outbox_events WHERE action_id=a.action_id)
                AND e.state IN ('pending','armed') ORDER BY a.action_id LIMIT ?""",
                (limit,),
            ).fetchall()
            return tuple(decoded(MonitorAction, row) for row in rows)

    def _arm(self, action: MonitorAction) -> ActionEvent:
        current = self.store.action_events(action.action_id)[-1]
        if current.state == "armed" and current.owner == self.owner:
            return current
        return self.store.append_action_event(
            action.action_id,
            expected_seq=current.sequence,
            state="armed",
            owner=self.owner,
            reason="followup_reconciled" if current.state == "armed" else None,
        )

    def _dispatch(self, action: MonitorAction) -> bool:
        armed = self._arm(action)
        assert action.request_id is not None
        row = self.requests.get(action.request_id)
        if row is not None and (row.symbol, row.horizon) != (action.symbol, action.horizon):
            self.store.append_action_event(
                action.action_id,
                expected_seq=armed.sequence,
                state="failed",
                owner=self.owner,
                reason="followup_request_conflict",
            )
            return False
        if row is None:
            self.requests.enqueue(action.request_id, action.symbol, action.horizon)
        # ACK itself atomically checks the actual immutable queue UUID/symbol/horizon.
        self.store.append_action_event(
            action.action_id,
            expected_seq=armed.sequence,
            state="acknowledged",
            owner=self.owner,
            receipt_sha256=digest(
                {
                    "request_id": action.request_id,
                    "symbol": action.symbol,
                    "horizon": action.horizon,
                }
            ),
        )
        return True

    def dispatch(self, *, limit: int = 64) -> int:
        if type(limit) is not int or not 1 <= limit <= 256:
            raise ValueError("单轮后继对账数量须为1至256。")
        count = 0
        for action in self._pending(limit):
            try:
                count += self._dispatch(action)
            except (CoreError, sqlite3.Error) as error:
                logger.error(
                    "monitor_followup_reconciliation_failed",
                    extra={"action_id": action.action_id, "exception_type": type(error).__name__},
                )
        return count
