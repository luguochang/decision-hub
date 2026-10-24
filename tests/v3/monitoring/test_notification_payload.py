from pathlib import Path

from packages.core_v3.monitoring.notification_storage import NotificationStore

from .test_notification_support import notification_environment


def test_actual_trigger_payload_is_stable_escaped_and_not_execution_permission(
    tmp_path: Path,
) -> None:
    monitors, action_id = notification_environment(tmp_path)
    store = NotificationStore(monitors)
    first = store.prepare(action_id)
    reopened = NotificationStore(monitors).prepare(action_id)
    assert first == reopened and first.notification_id
    assert "79999.12345678901234567890123456789" in first.text
    assert "<script>" not in first.html and "&lt;script&gt;" in first.html
    assert "\\[复查\\]" in first.markdown
    assert "\r" not in first.title and "\n" not in first.title
    assert "不授予执行许可" in first.text
    assert first.action.source_report_id is None
    assert monitors.action_events(action_id)[-1].state == "pending"
    assert [item.kind for item in monitors.pending_actions()].count("followup") == 1
