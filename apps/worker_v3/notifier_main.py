"""显式配置的独立通知入口；不执行分钟采集、研究或PAPER交易。"""

import argparse
import asyncio
import logging
import signal
from collections.abc import Sequence
from pathlib import Path

from packages.core_v3.errors import CoreError
from packages.core_v3.monitoring.notification_channels import ChannelReply
from packages.core_v3.monitoring.notification_config import (
    NotificationProfile,
    ResolvedTarget,
    load_profiles,
    resolve_environment,
)
from packages.core_v3.monitoring.notification_http import HttpNotificationSender
from packages.core_v3.monitoring.notification_models import NotificationIntent
from packages.core_v3.monitoring.notification_smtp import SmtpNotificationSender
from packages.core_v3.monitoring.notification_storage import NotificationStore
from packages.core_v3.monitoring.notification_worker import NotificationWorker
from packages.core_v3.monitoring.notifier import Notifier
from packages.core_v3.monitoring.storage import MonitorStore
from packages.core_v3.reporting.storage import ReportStore
from packages.core_v3.research.artifacts import ArtifactStore


class ChannelSender:
    def __init__(self):
        self.http, self.smtp = HttpNotificationSender(), SmtpNotificationSender()

    async def send(
        self, profile: NotificationProfile, intent: NotificationIntent, target: ResolvedTarget
    ) -> ChannelReply:
        sender = self.smtp if profile.channel == "email" else self.http
        return await sender.send(profile, intent, target)

    async def aclose(self) -> None:
        await self.http.aclose()


def build_worker(
    database: Path, profiles_path: Path, pc_origin: str | None
) -> tuple[NotificationWorker, ChannelSender]:
    database = database.resolve()
    profiles = load_profiles(profiles_path)
    artifacts = ArtifactStore(database, database.parent / "artifacts")
    reports = ReportStore(database, database.parent / "reports")
    monitors = MonitorStore(database, artifacts=artifacts, reports=reports)
    store, sender = NotificationStore(monitors, pc_origin=pc_origin), ChannelSender()
    return NotificationWorker(Notifier(store, profiles, resolve_environment, sender)), sender


async def _run(database: Path, profiles: Path, pc_origin: str | None) -> None:
    worker, sender = build_worker(database, profiles, pc_origin)
    handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}

    def stop(_signal: int, _frame: object) -> None:
        worker.stop()

    try:
        for sig in handlers:
            signal.signal(sig, stop)
        await worker.run_forever()
    finally:
        for sig, handler in handlers.items():
            signal.signal(sig, handler)
        await sender.aclose()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--profiles", type=Path, required=True)
    parser.add_argument("--pc-origin", default=None)
    args = parser.parse_args(argv)
    try:
        asyncio.run(_run(args.db, args.profiles, args.pc_origin))
        return 0
    except Exception as error:
        logging.getLogger(__name__).error(
            "notification_worker_stopped",
            extra={
                "error_code": error.code.value if isinstance(error, CoreError) else None,
                "exception_type": type(error).__name__,
            },
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
