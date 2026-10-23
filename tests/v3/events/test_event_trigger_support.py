"""只接受事件意图的合成幂等 sink，不调用普通研究队列或模型。"""

from datetime import timedelta

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.events.trigger_models import (
    EventResearchIntent,
    EventSinkReceipt,
    EventTriggerPolicy,
    SourceFreshnessRule,
)
from packages.core_v3.feature_store.calendar_models import CalendarSourceSpec
from tests.v3.feature_store.test_calendar_support import AT

DUE = AT + timedelta(days=2, hours=18)


def policy(spec: CalendarSourceSpec, lead: int = 48) -> EventTriggerPolicy:
    return EventTriggerPolicy(
        policy_id="synthetic-event-preplan",
        known_at=AT,
        lead_hours=lead,
        symbols=("BTC-USDT-PERP",),
        horizons=("4h",),
        sources=(
            SourceFreshnessRule(
                source_id=spec.source_id,
                source_uri=spec.source_uri,
                coverage_start=spec.coverage_start,
                coverage_end=spec.coverage_end,
                families=("FOMC",),
                release_keys=tuple(b.release_key for b in spec.bindings),
                max_age_seconds=3600,
            ),
        ),
    )


class Sink:
    def __init__(self, lose_ack: bool = False, accepted: bool = True) -> None:
        self.receipts: dict[str, EventSinkReceipt] = {}
        self.posts: list[EventResearchIntent] = []
        self.lose_ack, self.accepted = lose_ack, accepted

    async def submit(self, intent: EventResearchIntent) -> EventSinkReceipt:
        self.posts.append(intent)
        receipt = EventSinkReceipt(request_id=intent.request_id, input_sha256=intent.input_sha256)
        old = self.receipts.get(intent.request_id)
        if old is not None and old != receipt:
            raise CoreError(ErrorCode.REPLAY_MISMATCH, "合成 sink 幂等身份冲突。")
        if self.accepted:
            self.receipts[intent.request_id] = receipt
        if self.lose_ack:
            raise TimeoutError("synthetic unknown ACK")
        return receipt

    async def lookup(self, request_id: str) -> EventSinkReceipt | None:
        return self.receipts.get(request_id)
