"""独立 v3 API；健康检查不打开库，研究请求按需持久化。"""

from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI

from apps.api_v3.config import database_path
from apps.api_v3.report_routes import report_router
from apps.api_v3.research_routes import research_router
from packages.core_v3.reporting.storage import ReportStore
from packages.core_v3.research.request_queue import RequestStore
from packages.core_v3.research.state_machine import ResearchStore


def create_app(
    *,
    db_path: Path | None = None,
    requests: RequestStore | None = None,
    runs: ResearchStore | None = None,
    reports: ReportStore | None = None,
) -> FastAPI:
    path = (
        db_path
        or (requests.db_path if requests else None)
        or (runs.db_path if runs else None)
        or (reports.db_path if reports else None)
        or database_path()
    ).resolve()
    if any(store is not None and store.db_path != path for store in (requests, runs, reports)):
        raise ValueError("API 注入的请求库与研究库必须相同。")

    @lru_cache(maxsize=1)
    def stores() -> tuple[RequestStore, ResearchStore]:
        return requests or RequestStore(path), runs or ResearchStore(path)

    @lru_cache(maxsize=1)
    def report_store() -> ReportStore:
        return reports or ReportStore(path, path.parent / "reports")

    application = FastAPI(title="Decision Hub v3 API", version="0.1.0")
    application.include_router(research_router(stores, report_store))
    application.include_router(report_router(report_store))

    async def health() -> dict[str, str]:
        return {"status": "ok"}

    application.add_api_route("/health", health, methods=["GET"])
    return application


app = create_app()


def run() -> None:
    import uvicorn

    uvicorn.run("apps.api_v3.main:app", host="127.0.0.1", port=8050)
