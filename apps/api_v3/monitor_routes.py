"""PC 监控管理，只写定义命令并读取已有事实。"""

from collections.abc import Callable

from fastapi import APIRouter, Request

from apps.api_v3.monitor_models import MonitorCreate, MonitorDisable, MonitorRevise
from apps.api_v3.monitor_projection import fail, invoke, parse_command, query_integer
from packages.core_v3.errors import ErrorCode
from packages.core_v3.monitoring.models import MonitorRevision, uuid_text
from packages.core_v3.monitoring.read_models import (
    MonitorCommandResult,
    MonitorDetail,
    MonitorHistory,
    MonitorPage,
    MonitorTemplate,
    PublicProfileSummary,
)
from packages.core_v3.monitoring.read_queries import MonitorReadQueries


def required(queries: Callable[[], MonitorReadQueries | None]) -> MonitorReadQueries:
    result = queries()
    if result is None:
        fail(503, "monitor_not_configured", "监控尚未启用。")
    return result


def result_for(query: MonitorReadQueries, committed: MonitorRevision) -> MonitorCommandResult:
    current = query.monitors.get(committed.monitor_id)
    if current is None:
        fail(409, "monitor_projection_missing", "监控提交后状态无法核验。")
    return MonitorCommandResult(committed=committed, current=current)


class MonitorRoutes:
    def __init__(
        self,
        queries: Callable[[], MonitorReadQueries | None],
        profiles: tuple[PublicProfileSummary, ...] | None,
        origins: tuple[str, ...],
    ) -> None:
        self.queries, self.profiles, self.origins = queries, profiles, origins

    def query(self) -> MonitorReadQueries:
        return required(self.queries)

    def list_monitors(self, request: Request) -> MonitorPage:
        query = self.query()
        limit = query_integer(request, "limit", default=50)
        assert limit is not None
        return invoke(
            lambda: query.list_page(cursor=request.query_params.get("cursor"), limit=limit)
        )

    def get(self, monitor_id: str) -> MonitorDetail:
        detail = invoke(lambda: self.query().detail(monitor_id))
        if detail is None:
            fail(404, "monitor_not_found", "未找到监控。", ErrorCode.FEATURE_NOT_FOUND)
        return detail

    def history(self, monitor_id: str, request: Request) -> MonitorHistory:
        query = self.query()
        limit = query_integer(request, "limit", default=50)
        before = query_integer(request, "before_sequence", default=None)
        assert limit is not None
        return invoke(lambda: query.history(monitor_id, before_sequence=before, limit=limit))

    async def create(self, request: Request) -> MonitorCommandResult:
        query = self.query()
        body = await parse_command(request, MonitorCreate, self.origins)
        return invoke(
            lambda: result_for(
                query, query.monitors.create(body.monitor_id, body.spec, command_id=body.command_id)
            )
        )

    async def revise(self, monitor_id: str, request: Request) -> MonitorCommandResult:
        query = self.query()
        invoke(lambda: uuid_text(monitor_id))
        body = await parse_command(request, MonitorRevise, self.origins)
        return invoke(
            lambda: result_for(
                query,
                query.monitors.revise(
                    monitor_id,
                    body.spec,
                    expected_revision=body.expected_revision,
                    expected_generation=body.expected_generation,
                    command_id=body.command_id,
                ),
            )
        )

    async def disable(self, monitor_id: str, request: Request) -> MonitorCommandResult:
        query = self.query()
        invoke(lambda: uuid_text(monitor_id))
        body = await parse_command(request, MonitorDisable, self.origins)
        return invoke(
            lambda: result_for(
                query,
                query.monitors.disable(
                    monitor_id,
                    expected_revision=body.expected_revision,
                    expected_generation=body.expected_generation,
                    command_id=body.command_id,
                ),
            )
        )

    def command(self, command_id: str) -> MonitorRevision:
        committed = invoke(lambda: self.query().command(command_id))
        if committed is None:
            fail(
                404,
                "monitor_command_not_found",
                "暂未查到此命令的提交事实。",
                ErrorCode.FEATURE_NOT_FOUND,
            )
        return committed

    def public_profiles(
        self,
    ) -> dict[str, object]:
        self.query()
        return {
            "state": "not_configured" if self.profiles is None else "configured",
            "profiles": []
            if self.profiles is None
            else [item.model_dump(mode="json") for item in self.profiles],
        }

    def template(self, report_id: str, request: Request) -> MonitorTemplate:
        query = self.query()
        return invoke(
            lambda: query.report_template(
                report_id,
                side=request.query_params.get("side", "long"),
                kind=request.query_params.get("kind", "plan_trigger"),
            )
        )


def monitor_router(
    queries: Callable[[], MonitorReadQueries | None],
    *,
    profiles: tuple[PublicProfileSummary, ...] | None,
    origins: tuple[str, ...],
) -> APIRouter:
    router = APIRouter(prefix="/api/v3", tags=["monitors"])
    handlers = MonitorRoutes(queries, profiles, origins)
    routes = (
        ("/monitors", handlers.list_monitors, ["GET"]),
        ("/monitors", handlers.create, ["POST"]),
        ("/monitors/{monitor_id}", handlers.get, ["GET"]),
        ("/monitors/{monitor_id}/history", handlers.history, ["GET"]),
        ("/monitors/{monitor_id}/revisions", handlers.revise, ["POST"]),
        ("/monitors/{monitor_id}/disable", handlers.disable, ["POST"]),
        ("/monitor-commands/{command_id}", handlers.command, ["GET"]),
        ("/monitor-profiles", handlers.public_profiles, ["GET"]),
        ("/monitor-report-template/{report_id}", handlers.template, ["GET"]),
    )
    for path, endpoint, methods in routes:
        router.add_api_route(path, endpoint, methods=methods)
    return router
