"""Owner-authorized saved evidence inputs; no header-only or archive fallback."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.hub_api.delivery_routes import _linked_command_receipt_in_session
from packages.kernel.decision_hub_kernel.application.research_submission import (
    owner_root_creation_receipt_in_session,
)
from packages.kernel.decision_hub_kernel.persistence.db import Database, RunRoleOutputRecord
from packages.kernel.decision_hub_kernel.ports.evidence_input_readback import EvidenceInputReadbackV1
from packages.workbench_adapters.evidence_inputs import EvidenceInputQuery

EvidenceInputOwnerResolver = Callable[[Request], str]


def _authorize_input(session: Session, run_id: str, evidence_id: str, owner: str) -> None:
    if not owner or owner != owner.strip() or len(owner) > 128 or owner in {
        "research-observation-api", "legacy-research-command-internal",
    }:
        raise PermissionError("research_evidence_input_owner_invalid")
    if evidence_id.startswith("library:"):
        raise PermissionError("research_evidence_input_library_receipt_required")
    linked = _linked_command_receipt_in_session(session, run_id, owner)
    if linked is None and owner_root_creation_receipt_in_session(session, run_id, owner) is None:
        raise PermissionError("research_evidence_input_owner_binding_unavailable")
    # Original library inputs retain their dedicated private-document authority.
    # The generic reader does not adopt that permission or call another route.
    row = session.scalar(select(RunRoleOutputRecord).where(
        RunRoleOutputRecord.run_id == run_id, RunRoleOutputRecord.role == "research_task_request",
    ).execution_options(populate_existing=True))
    if row is None:
        raise PermissionError("research_evidence_input_private_scope_unavailable")
    if row is not None:
        if (
            row.schema_version != "research-task-request.v1"
            or hashlib.sha256(row.payload_json.encode("utf-8")).hexdigest() != row.payload_hash
        ):
            raise ValueError("research_evidence_input_task_original_changed")
        body = json.loads(row.payload_json)
        if (
            not isinstance(body, dict) or body.get("run_id") != run_id
            or body.get("schema_version") != row.schema_version
        ):
            raise ValueError("research_evidence_input_task_original_changed")
        library = body.get("library_inputs", [])
        if not isinstance(library, list) or any(not isinstance(item, dict) for item in library):
            raise ValueError("research_evidence_input_task_original_changed")
        if any(item.get("evidence_id") == evidence_id for item in library):
            raise PermissionError("research_evidence_input_library_receipt_required")


def evidence_input_router(
    database: Database, data_root: Path, *,
    owner_resolver: EvidenceInputOwnerResolver | None = None,
) -> APIRouter:
    router = APIRouter(tags=["research-evidence-input"])
    query = EvidenceInputQuery(database, data_root, _authorize_input)

    @router.get(
        "/v1/research/runs/{run_id}/evidence/{evidence_id}/input",
        response_model=EvidenceInputReadbackV1,
    )
    def original_input(
        run_id: str, evidence_id: str, request: Request, response: Response,
    ) -> EvidenceInputReadbackV1:
        # Only trusted application composition may inject a resolver. Neither an
        # owner header nor an existing stored receipt authenticates the caller.
        resolver = owner_resolver or getattr(
            request.app.state, "research_evidence_input_owner_resolver", None,
        )
        if resolver is None or not callable(resolver):
            raise HTTPException(403, "research_evidence_input_owner_authority_unavailable")
        try:
            owner = resolver(request)
            if not isinstance(owner, str) or not owner:
                raise PermissionError("research_evidence_input_owner_authentication_required")
            value = query.read(run_id, evidence_id, owner)
            response.headers["Cache-Control"] = "private, no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
            return value
        except PermissionError as error:
            raise HTTPException(403, "research_evidence_input_owner_permission_required") from error
        except KeyError as error:
            raise HTTPException(404, "research_evidence_input_not_found") from error
        except (ValueError, TypeError, OSError) as error:
            raise HTTPException(409, "research_evidence_input_original_verification_failed") from error

    return router
