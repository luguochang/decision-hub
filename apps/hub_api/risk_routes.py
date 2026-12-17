"""Local market risk read projections and idempotent owner commands."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Header, HTTPException
from pydantic import AwareDatetime

from packages.contracts_py.decision_hub_contracts.generated.market_risk_view import (
    RiskAlertView,
    RiskMonitorCommand,
    RiskMonitorCommandReceipt,
    RiskReceiptCommand,
    RiskReceiptView,
    RiskScopesView,
    RiskSummaryView,
    RiskTimelineView,
)
from packages.kernel.decision_hub_kernel.application.risk_monitor import RiskMonitorService
from packages.kernel.decision_hub_kernel.persistence.db import Database, utcnow
from packages.query_views.market_risk import MarketRiskQuery


def risk_router(
    database: Database,
    data_root: Path,
    require_owner: Callable[[str | None], str],
    *,
    enabled: bool,
    clock: Callable[[], datetime] = utcnow,
) -> APIRouter:
    router = APIRouter(tags=["market-risk"])
    query = MarketRiskQuery(database, data_root, enabled=enabled, clock=clock)
    monitors = RiskMonitorService(database, clock=clock)

    def call[T, **P](function: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
        try:
            return function(*args, **kwargs)
        except KeyError as exc:
            raise HTTPException(404, "risk_object_not_found") from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.get("/v1/risk/scopes", response_model=RiskScopesView)
    def scopes():
        return query.catalog()

    @router.get("/v1/risk/scopes/{scope_id}/summary", response_model=RiskSummaryView)
    def summary(scope_id: str):
        return call(query.summary, scope_id)

    @router.get("/v1/risk/scopes/{scope_id}/timeline", response_model=RiskTimelineView)
    def timeline(scope_id: str, start: AwareDatetime, end: AwareDatetime):
        return call(query.timeline, scope_id, start=start, end=end)

    @router.get("/v1/risk/alerts/{alert_id}", response_model=RiskAlertView)
    def alert(alert_id: str):
        return call(query.alert, alert_id)

    def receipt(
        alert_id: str,
        command: RiskReceiptCommand,
        kind: Literal["display", "ack"],
        owner_id: str | None,
    ) -> RiskReceiptView:
        require_owner(owner_id)
        result = call(
            monitors.record_receipt,
            alert_id,
            kind,
            request_id=command.request_id,
            client_time=command.client_time,
        )
        return RiskReceiptView.model_validate(
            {
                "schema_version": "market-risk-receipt.v1",
                "alert_id": alert_id,
                "request_id": command.request_id,
                "status": "recorded",
                "recorded_at": result["received_at"],
            }
        )

    @router.post("/v1/risk/alerts/{alert_id}/display-receipt", response_model=RiskReceiptView)
    def display(
        alert_id: str,
        command: RiskReceiptCommand,
        owner_id: str | None = Header(None, alias="X-Owner-Id"),
    ):
        return receipt(alert_id, command, "display", owner_id)

    @router.post("/v1/risk/alerts/{alert_id}/ack", response_model=RiskReceiptView)
    def acknowledge(
        alert_id: str,
        command: RiskReceiptCommand,
        owner_id: str | None = Header(None, alias="X-Owner-Id"),
    ):
        return receipt(alert_id, command, "ack", owner_id)

    @router.post("/v1/risk/monitors/{plan_id}/command", response_model=RiskMonitorCommandReceipt)
    def monitor_command(
        plan_id: str,
        command: RiskMonitorCommand,
        owner_id: str | None = Header(None, alias="X-Owner-Id"),
    ):
        require_owner(owner_id)
        if command.action == "resume" and not enabled:
            raise HTTPException(409, "risk_monitor_not_enabled")
        call(monitors.command, plan_id, command.action, request_id=command.request_id)
        return RiskMonitorCommandReceipt(
            schema_version="market-risk-monitor-command-receipt.v1",
            plan_id=plan_id,
            request_id=command.request_id,
            action=command.action,
            status="applied",
            monitor=call(query.monitor, plan_id),
        )

    return router
