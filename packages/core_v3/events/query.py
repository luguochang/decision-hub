"""准备窗口独立于预测目标窗口，查询不能静默裁剪较远的重大事件。"""

from datetime import datetime

from packages.core_v3.events.models import CalendarEventView
from packages.core_v3.events.storage import EventStore
from packages.core_v3.feature_store.consensus_models import EconomicFamily, utc


def upcoming_events(
    store: EventStore,
    *,
    as_of: datetime,
    preparation_start: datetime,
    preparation_end: datetime,
    families: tuple[EconomicFamily, ...],
) -> tuple[CalendarEventView, ...]:
    start, end, cutoff = utc(preparation_start), utc(preparation_end), utc(as_of)
    if start > end:
        raise ValueError("事件准备窗口倒置。")
    result: list[CalendarEventView] = []
    for event_id in store.event_ids():
        view = store.read_as_of(event_id, cutoff)
        if (
            view is not None
            and view.schedule.binding.family in families
            and view.schedule.scheduled_at is not None
            and start <= view.schedule.scheduled_at <= end
        ):
            result.append(view)
    return tuple(result)
