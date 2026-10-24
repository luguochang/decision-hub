"""固定HTTP适配器直接调用离线transport，永远没有在线Client兜底。"""

import base64
from pathlib import Path

import httpx

from packages.core_v3.evaluation.replay_models import HttpRecording, NativeRecording, Outcome
from packages.core_v3.evaluation.replay_store import (
    ReadOnlyCassetteStore,
    problem,
    read_original,
    resolve,
)
from packages.core_v3.research.cassette import ReplayTransport


def checked_store(root: Path, spec: HttpRecording | NativeRecording) -> ReadOnlyCassetteStore:
    read_original(root, spec.database)
    store = ReadOnlyCassetteStore(resolve(root, spec.database.path), resolve(root, spec.directory))
    channel = spec.cassette_id + (":dsh-outcomes" if spec.adapter == "native" else "")
    if store.rows(channel) != tuple((pin.sequence, pin.original.sha256) for pin in spec.exchanges):
        problem("exchange_coverage_changed")
    for index, pin in enumerate(spec.exchanges):
        if (
            pin.sequence != index
            or resolve(root, pin.original.path) != store.directory / f"{pin.original.sha256}.json"
        ):
            problem("exchange_identity_changed")
        read_original(root, pin.original)
        if store.load(channel, index).request != pin.request:
            problem("registered_request_changed")
    return store


def replay_http(root: Path, spec: HttpRecording) -> Outcome:
    store = checked_store(root, spec)
    replay = ReplayTransport(store, spec.cassette_id)
    last_status = 0
    for pin in spec.exchanges:
        try:
            request = httpx.Request(
                pin.request.method,
                pin.request.url,
                headers=pin.request.headers,
                content=base64.b64decode(pin.request.body_b64, validate=True),
            )
        except httpx.InvalidURL:
            problem("http_recorded_request_url_invalid", "corrupt")
        try:
            response = replay.handle_request(request)
        except httpx.TransportError as error:
            if replay.sequence != len(spec.exchanges):
                problem("failure_before_registered_end")
            return Outcome(
                kind="error",
                namespace="http_transport",
                code=type(error).__name__,
                consumed=replay.sequence,
            )
        try:
            response.read()
            last_status = response.status_code
        except httpx.DecodingError:
            problem("http_recorded_body_decoding_invalid", "corrupt")
        finally:
            response.close()
    if last_status >= 400:
        return Outcome(
            kind="error", namespace="http_status", code=str(last_status), consumed=replay.sequence
        )
    return Outcome(kind="success", namespace="none", code="success", consumed=replay.sequence)
