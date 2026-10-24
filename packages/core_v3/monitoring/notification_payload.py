"""仅从已提交命中构造提醒，动态文本按目标格式转义。"""

import html
import re
from datetime import datetime
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, uuid5

from pydantic import TypeAdapter

from packages.core_v3.monitoring.evaluator_models import MinuteObservation
from packages.core_v3.monitoring.models import canonical
from packages.core_v3.monitoring.notification_models import NotificationIntent
from packages.core_v3.monitoring.persistence import connection, decoded, mismatch
from packages.core_v3.monitoring.records import ConditionLog, MonitorAction, MonitorTrigger
from packages.core_v3.monitoring.repository import load_revision
from packages.core_v3.monitoring.storage import MonitorStore


def markdown_escape(value: str) -> str:
    return re.sub(r"([_*\[\]()~`>#+\-=|{}.!\\])", r"\\\1", value)


def _source(store: MonitorStore, action_id: str):
    with connection(store.db_path) as db:
        row = db.execute("SELECT * FROM monitor_outbox WHERE action_id=?", (action_id,)).fetchone()
        if row is None:
            raise mismatch("notification_action_missing")
        action = decoded(MonitorAction, row)
        row = db.execute(
            "SELECT * FROM monitor_triggers WHERE trigger_id=?", (action.trigger_id,)
        ).fetchone()
        if row is None:
            raise mismatch("notification_trigger_missing")
        trigger = decoded(MonitorTrigger, row)
        revision = load_revision(db, action.monitor_id, action.revision)
        row = db.execute(
            "SELECT * FROM condition_logs WHERE monitor_id=? AND sequence=?",
            (action.monitor_id, trigger.log_sequence),
        ).fetchone()
        if revision is None or row is None:
            raise mismatch("notification_source_missing")
        return action, trigger, revision, decoded(ConditionLog, row)


def build_notification(
    store: MonitorStore, action_id: str, *, prepared_at: datetime, pc_origin: str | None = None
) -> NotificationIntent:
    action, trigger, revision, log = _source(store, action_id)
    store.validate_source(revision.spec)
    prices: list[str] = []
    for ref in log.evaluation.observations:
        actual = store.artifacts.get_observation(ref.observation_id)
        if actual is None or (actual.source_id, actual.known_at, actual.content_sha256) != (
            ref.source_id,
            ref.known_at,
            ref.content_sha256,
        ):
            raise mismatch("notification_observation_mismatch")
        raw = store.artifacts.read(ref.content_sha256)
        if revision.spec.origin in ("manual_price", "report_plan"):
            point = MinuteObservation(
                symbol=action.symbol,
                reference=ref,
                raw=TypeAdapter(tuple[str, ...]).validate_json(raw, strict=True),
                source_uri=actual.source_uri,
            )
            prices.append(f"{point.reference.event_at.isoformat()} 收盘价 {point.price}")
    notification_id = str(uuid5(NAMESPACE_URL, "decision-hub:notification:" + action_id))
    lines = [
        revision.spec.label,
        "观察条件：" + canonical(revision.spec.condition.model_dump(mode="json")),
        "实际触发时刻：" + trigger.created_at.isoformat(),
        *prices,
        "提醒只记录观察条件满足，不授予执行许可；两侧研究候选仍未激活。",
        "通知编号：" + notification_id,
    ]
    if action.source_report_id is not None:
        lines.append("来源报告：" + action.source_report_id)
        if pc_origin is not None:
            parsed = urlsplit(pc_origin)
            if (
                parsed.scheme not in ("http", "https")
                or not parsed.netloc
                or parsed.username
                or parsed.password
                or parsed.query
                or parsed.fragment
                or parsed.path not in ("", "/")
            ):
                raise ValueError("报告链接须使用显式无凭据PC origin。")
            lines.append(pc_origin.rstrip("/") + "/reports/" + action.source_report_id)
    text = "\n".join(lines)
    return NotificationIntent(
        notification_id=notification_id,
        prepared_at=prepared_at,
        action=action,
        revision=revision,
        log=log,
        trigger=trigger,
        title=f"{action.symbol.split('-')[0]} 条件提醒（{action.horizon}）",
        text=text,
        html="<p>" + html.escape(text).replace("\n", "<br>\n") + "</p>",
        markdown=markdown_escape(text),
    )
