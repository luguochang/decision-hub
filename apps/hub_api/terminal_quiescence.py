from collections.abc import Callable

from fastapi import APIRouter, Header, HTTPException
from packages.runtime_adapters.dsh_runtime.terminal_queue_recovery import (
    TerminalQueueAuthority,
    terminal_queue_authority_in_session,
)

from packages.kernel.decision_hub_kernel.persistence.db import Database


def terminal_quiescence_router(
    database: Database,
    authenticate: Callable[[str | None], None],
) -> APIRouter:
    router = APIRouter()

    @router.get(
        "/v1/dsh/sessions/{run_id}/terminal-quiescence-authority",
        response_model=TerminalQueueAuthority,
    )
    def authority(
        run_id: str,
        bridge_key: str | None = Header(None, alias="X-Decision-Hub-Bridge-Key"),
    ) -> TerminalQueueAuthority:
        authenticate(bridge_key)
        try:
            with database.session() as session:
                if session.get_bind().dialect.name == "sqlite":
                    session.connection().exec_driver_sql("BEGIN")
                return terminal_queue_authority_in_session(session, run_id)
        except (ValueError, TypeError) as exc:
            raise HTTPException(409, "terminal_queue_authority_unavailable") from exc

    return router
