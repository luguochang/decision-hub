"""公开读取只接受持久化终态报告，导出完整自包含JSON。"""

from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Response

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.reporting.report_builder import ReportView, report_view
from packages.core_v3.reporting.snapshot_models import canonical_bytes
from packages.core_v3.reporting.storage import ReportStore, StoredReport

type ReportId = Annotated[str, Path(pattern="^report-[0-9a-f]{64}$")]


def report_error(error: CoreError) -> HTTPException:
    return HTTPException(
        status_code=404 if error.code is ErrorCode.FEATURE_NOT_FOUND else 409,
        detail={
            "code": error.code.value,
            "reason": "report_unreadable",
            "message": "报告暂不可读，请检查研究状态与原件。",
        },
    )


def report_router(store: Callable[[], ReportStore]) -> APIRouter:
    router = APIRouter(prefix="/api/v3/reports", tags=["reports"])

    def published(report_id: str) -> StoredReport:
        try:
            found = store().get_published(report_id)
        except CoreError as error:
            raise report_error(error) from error
        if found is None:
            raise HTTPException(
                status_code=404,
                detail={
                    "code": ErrorCode.FEATURE_NOT_FOUND.value,
                    "reason": "report_not_found",
                    "message": "未找到已发布报告。",
                },
            )
        return found

    def get(report_id: ReportId) -> ReportView:
        try:
            return report_view(published(report_id))
        except CoreError as error:
            raise report_error(error) from error

    def export_json(report_id: ReportId) -> Response:
        stored = published(report_id)
        return Response(
            content=canonical_bytes(stored.snapshot.model_dump(mode="json")),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{report_id}.json"'},
        )

    def export_html(report_id: ReportId) -> Response:
        stored = published(report_id)
        from packages.core_v3.reporting.renderer import render_report

        try:
            content = render_report(stored)
        except CoreError as error:
            raise report_error(error) from error
        return Response(
            content=content,
            media_type="text/html",
            headers={"Content-Disposition": f'attachment; filename="{report_id}.html"'},
        )

    router.add_api_route("/{report_id}", get, methods=["GET"], response_model=ReportView)
    router.add_api_route("/{report_id}/json", export_json, methods=["GET"])
    router.add_api_route("/{report_id}/html", export_html, methods=["GET"])
    return router
