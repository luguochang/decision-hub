"""Lifetime fence for one native model binding callback; no authorization cache."""
import asyncio
import logging
import re
import time
from datetime import UTC, datetime
from hashlib import sha256
from threading import Event
from uuid import uuid4

from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool

from packages.contracts_py.decision_hub_contracts.generated.dsh_host_bridge import (
    DshModelDispatchBinding,
)
from packages.kernel.decision_hub_kernel.application.model_dispatch import ModelDispatchService
from packages.kernel.decision_hub_kernel.persistence.operation_phases import (
    OperationPhases,
    PhaseObservation,
)
from packages.kernel.decision_hub_kernel.persistence.sqlite_busy import (
    is_sqlite_initial_begin_busy,
)

MAX_MODEL_BINDING_BUDGET_MS = 30_000


def _diagnostic_identity(value: str | None) -> str:
    try:
        if value is None:
            return "None"
        if re.fullmatch(
            r"run_[a-f0-9]{32}|dsh_[a-f0-9]{64}|[a-f0-9]{32}|"
            r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", value,
        ):
            return value
        return "sha256_" + sha256(value.encode("utf-8", errors="surrogatepass")).hexdigest()
    except Exception:
        return "None"


async def bind_model_request(
    request: Request, service: ModelDispatchService, payload: DshModelDispatchBinding,
) -> DshModelDispatchBinding:
    raw = request.headers.get("x-decision-hub-model-binding-budget-ms")
    if raw is not None and (
        len(raw) > 5 or not raw.isascii() or not raw.isdigit()
        or not 1_000 <= int(raw) <= MAX_MODEL_BINDING_BUDGET_MS
    ):
        raise HTTPException(status_code=400, detail="dsh_model_binding_budget_invalid")
    budget_ms = MAX_MODEL_BINDING_BUDGET_MS if raw is None else int(raw)
    # Diagnostic work consumes this same budget; it cannot extend callback life.
    deadline = time.monotonic() + budget_ms / 1000
    operation_id = uuid4().hex
    candidate_request_id = request.scope.get("decision_hub_request_id")
    request_id = (
        candidate_request_id if isinstance(candidate_request_id, str)
        and re.fullmatch(r"[a-f0-9]{32}", candidate_request_id) else "None"
    )
    began = time.monotonic()
    identities = (
        request_id, _diagnostic_identity(payload.run_id),
        _diagnostic_identity(payload.dsh_session_id),
        _diagnostic_identity(payload.execution_session_id),
        _diagnostic_identity(payload.parent_session_id), payload.generation,
        payload.request_hash,
    )
    observation_count = 0

    def observe(
        phase: str, state: str = "finished", error: BaseException | None = None,
    ) -> None:
        nonlocal observation_count
        if observation_count >= 32:
            return
        observation_count += 1
        try:
            logging.getLogger("uvicorn.error").warning(
                "dsh_model_binding_request_phase operation_id=%s request_id=%s "
                "run=%s session=%s execution_session=%s parent_session=%s generation=%s "
                "request_hash=%s phase=%s state=%s observed_at=%s "
                "elapsed_ms=%.3f error_type=%s",
                operation_id, *identities, phase, state, datetime.now(UTC).isoformat(),
                (time.monotonic() - began) * 1000,
                type(error).__name__ if error is not None else None,
            )
        except Exception:
            # Observation never grants permission or changes the original outcome.
            pass

    # The middleware reads this server-owned callback only for ASGI response
    # handoff. It never reads or logs headers, response body or request payload.
    request.scope["decision_hub_model_binding_response_observer"] = observe
    observe("callback_entered", "started")

    def phase_observer(observation: PhaseObservation) -> None:
        logging.getLogger("uvicorn.error").warning(
            "dsh_model_binding_phase operation_id=%s process_id=%s phase=%s "
            "state=%s observed_at=%s elapsed_ms=%.3f error_type=%s sqlite_code=%s "
            "request_id=%s run=%s session=%s execution_session=%s "
            "parent_session=%s generation=%s request_hash=%s",
            observation.operation_id, observation.process_id, observation.phase,
            observation.state, observation.observed_at, observation.elapsed_ms,
            observation.error_type, observation.sqlite_error_code, *identities,
        )

    phases = OperationPhases(phase_observer, operation_id=operation_id)
    disconnected = Event()

    def check() -> None:
        if disconnected.is_set():
            observe("request_cancelled", "error")
            raise ValueError("dsh_model_binding_cancelled")
        if time.monotonic() >= deadline:
            observe("request_budget_elapsed", "error")
            raise ValueError("dsh_model_binding_budget_elapsed")

    stop_watcher = asyncio.Event()

    async def watch() -> None:
        try:
            while not stop_watcher.is_set():
                is_disconnected = await request.is_disconnected()
                if is_disconnected:
                    observe("disconnect_observed")
                    disconnected.set()
                    return
                # Starlette's AnyIO CancelScope can consume the task cancellation.
                # Preserve a disconnect just observed, then end the receive loop.
                if stop_watcher.is_set():
                    return
                await asyncio.sleep(0.025)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            observe("disconnect_observer_error", "error", error)
            # A broken request observer cannot grant this callback a writer.
            disconnected.set()

    # Capture before the first receive probe: its AnyIO scope can also consume
    # an external cancellation before the watcher has been created.
    callback_task = asyncio.current_task()
    callback_cancelling = callback_task.cancelling() if callback_task is not None else 0
    if await request.is_disconnected():
        disconnected.set()
    if callback_task is not None and callback_task.cancelling() > callback_cancelling:
        disconnected.set()
        raise asyncio.CancelledError
    check()
    watcher = asyncio.create_task(watch())

    def bind_in_thread() -> DshModelDispatchBinding:
        observe("threadpool_entered", "started")
        try:
            witness_hash = request.headers.get("x-decision-hub-harness-witness")
            if witness_hash is None:
                result = service.bind(payload, request_check=check, diagnostics=phases)
            else:
                if not re.fullmatch(r"[a-f0-9]{64}", witness_hash):
                    raise ValueError("harness_root_witness_header_invalid")
                result = service.bind(payload, request_check=check, diagnostics=phases,
                                      harness_witness_hash=witness_hash)
        except BaseException as error:
            observe("service_error", "error", error)
            # The real SQLite error and exact initial BEGIN statement prove no
            # writer was acquired. Post-write/COMMIT errors cannot use this code.
            # No replay is performed here; the Host preserves this bounded cause.
            if is_sqlite_initial_begin_busy(error):
                raise HTTPException(
                    status_code=409, detail="dsh_model_binding_writer_busy",
                ) from error
            raise
        observe("service_returned")
        return result

    callback_succeeded = False
    try:
        observe("threadpool_queued", "started")
        result = await run_in_threadpool(bind_in_thread)
        observe("threadpool_returned")
        check()
        observe("callback_return_ready")
        callback_succeeded = True
        return result
    except asyncio.CancelledError as error:
        observe("request_task_cancelled", "error", error)
        disconnected.set()
        raise
    finally:
        observe("watcher_shutdown", "started")
        stop_watcher.set()
        watcher.cancel()
        try:
            await watcher
        except asyncio.CancelledError:
            # Only the watcher's own cancellation is consumed here. A caller
            # abort during shutdown must never turn an aborted request into 200.
            if callback_task is not None and callback_task.cancelling() > callback_cancelling:
                disconnected.set()
                raise
        except BaseException as error:
            observe("watcher_shutdown", "error", error)
            raise
        finally:
            observe("watcher_shutdown")
        # Cancellation propagated to the watcher can also be consumed by its
        # AnyIO scope. Retain the callback's cancellation even in that case.
        if callback_task is not None and callback_task.cancelling() > callback_cancelling:
            disconnected.set()
            raise asyncio.CancelledError
        if callback_succeeded:
            # A true disconnect can arrive in the final receive/join after the
            # pre-return fence. Never send a successful receipt in that race.
            check()
