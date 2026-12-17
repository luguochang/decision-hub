"""独立 v3 API；健康检查不打开库，研究请求按需持久化。"""

from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI

from apps.api_v3.config import database_path
from apps.api_v3.monitor_projection import selected_path
from apps.api_v3.monitor_routes import monitor_router
from apps.api_v3.report_routes import report_router
from apps.api_v3.research_routes import research_router
from packages.core_v3.monitoring.notification_storage import NotificationStore
from packages.core_v3.monitoring.read_models import PublicProfileSummary
from packages.core_v3.monitoring.read_queries import MonitorReadQueries
from packages.core_v3.monitoring.storage import MonitorStore
from packages.core_v3.reporting.storage import ReportStore
from packages.core_v3.research.request_queue import RequestStore
from packages.core_v3.research.state_machine import ResearchStore


def create_app(
    *,
    db_path: Path | None = None,
    requests: RequestStore | None = None,
    runs: ResearchStore | None = None,
    reports: ReportStore | None = None,
    monitors: MonitorStore | None = None,
    notifications: NotificationStore | None = None,
    monitor_profiles: tuple[PublicProfileSummary, ...] | None = None,
    monitor_origins: tuple[str, ...] = ("http://127.0.0.1:8051", "http://localhost:8051"),
) -> FastAPI:
    path = selected_path(db_path, (requests, runs, reports, monitors, notifications), database_path)
    if notifications is not None and monitors is None:
        raise ValueError("通知读取须显式注入监控存储。")
    profiles = (
        None
        if monitor_profiles is None
        else tuple(
            PublicProfileSummary.model_validate(item.model_dump(mode="python", warnings="error"))
            for item in monitor_profiles
        )
    )

    @lru_cache(maxsize=1)
    def stores() -> tuple[RequestStore, ResearchStore]:
        return requests or RequestStore(path), runs or ResearchStore(path)

    @lru_cache(maxsize=1)
    def report_store() -> ReportStore:
        return reports or ReportStore(path, path.parent / "reports")

    @lru_cache(maxsize=1)
    def monitor_queries() -> MonitorReadQueries | None:
        return (
            None
            if monitors is None
            else MonitorReadQueries(
                monitors, notifications=notifications, reports=reports, requests=requests, runs=runs
            )
        )

    application = FastAPI(title="Decision Hub v3 API", version="0.1.0")
    application.include_router(research_router(stores, report_store))
    application.include_router(report_router(report_store))
    application.include_router(
        monitor_router(monitor_queries, profiles=profiles, origins=monitor_origins)
    )

    async def health() -> dict[str, str]:
        return {"status": "ok"}

    application.add_api_route("/health", health, methods=["GET"])
    return application


app = create_app()


def run() -> None:
    import uvicorn

    uvicorn.run("apps.api_v3.main:app", host="127.0.0.1", port=8050)
