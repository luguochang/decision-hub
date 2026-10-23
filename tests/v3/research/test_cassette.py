"""用临时 SQLite 和 HTTPX 真实流验证录制、持久化与严格离线回放。"""

import gzip
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research.cassette import CassetteStore, RecordingTransport, ReplayTransport

OKX_URL = "https://www.okx.com/api/v5/market/candles?instId=BTC-USDT-SWAP&bar=1m"
DSH_URL = "http://127.0.0.1:3097/api/sessions"


def make_store(tmp_path: Path) -> CassetteStore:
    return CassetteStore(tmp_path / "nested" / "recordings.sqlite3", tmp_path / "cassettes")


def record_response(
    store: CassetteStore, *, response: httpx.Response | None = None, cassette_id: str = "okx"
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert str(request.url) == OKX_URL
        return response if response is not None else httpx.Response(200, json={"code": "0"})

    with httpx.Client(
        transport=RecordingTransport(store, cassette_id, httpx.MockTransport(handler)),
        trust_env=False,
    ) as client:
        client.get(OKX_URL)


def test_okx_response_reopens_and_replays_without_a_network_transport(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    record_response(store, response=httpx.Response(200, headers={"x-source": "okx"}, content=b"[]"))
    reopened = make_store(tmp_path)
    with httpx.Client(transport=ReplayTransport(reopened, "okx"), trust_env=False) as client:
        response = client.get(OKX_URL)
    assert response.status_code == 200
    assert response.headers["x-source"] == "okx"
    assert response.content == b"[]"
    with closing(sqlite3.connect(tmp_path / "nested" / "recordings.sqlite3")) as connection:
        row = connection.execute(
            "SELECT sequence, request_fingerprint, content_sha256, recorded_at FROM cassettes"
        ).fetchone()
        assert row is not None and row[0] == 0
        assert len(row[1]) == len(row[2]) == 64
        assert datetime.fromisoformat(row[3]).utcoffset() == UTC.utcoffset(None)
    assert len(list((tmp_path / "cassettes").glob("*.json"))) == 1


def test_dsh_post_body_and_non_success_response_round_trip(tmp_path: Path) -> None:
    store = make_store(tmp_path)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.content == b'{"prompt":"research"}'
        return httpx.Response(429, headers=[("x-request-id", "dsh:1")], content=b"retry later")

    with httpx.Client(
        transport=RecordingTransport(store, "dsh", httpx.MockTransport(handler)), trust_env=False
    ) as client:
        recorded = client.post(DSH_URL, json={"prompt": "research"})
    with httpx.Client(transport=ReplayTransport(store, "dsh"), trust_env=False) as client:
        replayed = client.post(DSH_URL, json={"prompt": "research"})
    assert replayed.status_code == recorded.status_code == 429
    assert replayed.content == b"retry later"
    assert replayed.headers["x-request-id"] == "dsh:1"


def test_repeated_requests_append_in_order_even_after_reopening(tmp_path: Path) -> None:
    record_response(make_store(tmp_path), response=httpx.Response(200, text="first"))
    store = make_store(tmp_path)
    record_response(store, response=httpx.Response(503, text="second"))
    with httpx.Client(transport=ReplayTransport(store, "okx"), trust_env=False) as client:
        assert client.get(OKX_URL).text == "first"
        assert client.get(OKX_URL).status_code == 503
        with pytest.raises(CoreError) as caught:
            client.get(OKX_URL)
    assert caught.value.code is ErrorCode.REPLAY_MISMATCH
    assert len(list((tmp_path / "cassettes").glob("*.json"))) == 2


@pytest.mark.parametrize(
    ("method", "url", "body", "headers"),
    [
        ("GET", DSH_URL, b"original", {"content-type": "application/json"}),
        ("POST", DSH_URL + "/changed", b"original", {"content-type": "application/json"}),
        ("POST", DSH_URL, b"changed", {"content-type": "application/json"}),
        ("POST", DSH_URL, b"original", {"content-type": "text/plain"}),
    ],
)
def test_fingerprint_rejects_changed_request_without_consuming_sequence(
    tmp_path: Path, method: str, url: str, body: bytes, headers: dict[str, str]
) -> None:
    store = make_store(tmp_path)
    with httpx.Client(
        transport=RecordingTransport(
            store, "dsh", httpx.MockTransport(lambda _: httpx.Response(200, text="original"))
        ),
        trust_env=False,
    ) as client:
        client.post(DSH_URL, content=b"original", headers={"content-type": "application/json"})
    with httpx.Client(transport=ReplayTransport(store, "dsh"), trust_env=False) as client:
        with pytest.raises(CoreError) as caught:
            client.request(method, url, content=body, headers=headers)
        assert caught.value.code is ErrorCode.REPLAY_MISMATCH
        assert "original" not in str(caught.value)
        assert (
            client.post(
                DSH_URL, content=b"original", headers={"content-type": "application/json"}
            ).text
            == "original"
        )


def test_replay_rejects_request_order_instead_of_searching_later_entries(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    with httpx.Client(
        transport=RecordingTransport(
            store, "ordered", httpx.MockTransport(lambda _: httpx.Response(200))
        ),
        trust_env=False,
    ) as client:
        client.get("https://offline.invalid/first")
        client.get("https://offline.invalid/second")
    with httpx.Client(transport=ReplayTransport(store, "ordered"), trust_env=False) as client:
        with pytest.raises(CoreError) as caught:
            client.get("https://offline.invalid/second")
        assert caught.value.code is ErrorCode.REPLAY_MISMATCH
        assert client.get("https://offline.invalid/first").status_code == 200


def test_missing_cassette_raises_domain_error_without_fallback(tmp_path: Path) -> None:
    with httpx.Client(
        transport=ReplayTransport(make_store(tmp_path), "missing"), trust_env=False
    ) as client:
        with pytest.raises(CoreError) as caught:
            client.get("https://offline.invalid/no-network")
    assert caught.value.code is ErrorCode.CASSETTE_NOT_FOUND


@pytest.mark.parametrize("damage", ["alter", "remove"])
def test_missing_or_tampered_original_cannot_replay(tmp_path: Path, damage: str) -> None:
    store = make_store(tmp_path)
    record_response(store)
    original = next((tmp_path / "cassettes").glob("*.json"))
    if damage == "alter":
        original.write_bytes(original.read_bytes() + b" ")
    else:
        original.unlink()
    with httpx.Client(transport=ReplayTransport(store, "okx"), trust_env=False) as client:
        with pytest.raises(CoreError) as caught:
            client.get(OKX_URL)
    assert caught.value.code is ErrorCode.REPLAY_MISMATCH


def test_transport_read_timeout_is_persisted_and_rethrown_with_current_request(
    tmp_path: Path,
) -> None:
    store = make_store(tmp_path)

    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("read timed out", request=request)

    with httpx.Client(
        transport=RecordingTransport(store, "timeout", httpx.MockTransport(timeout)),
        trust_env=False,
    ) as client:
        with pytest.raises(httpx.ReadTimeout, match="read timed out"):
            client.get(OKX_URL)
    with httpx.Client(
        transport=ReplayTransport(make_store(tmp_path), "timeout"), trust_env=False
    ) as client:
        with pytest.raises(httpx.ReadTimeout, match="read timed out") as caught:
            client.get(OKX_URL)
        assert str(caught.value.request.url) == OKX_URL
        with pytest.raises(CoreError) as exhausted:
            client.get(OKX_URL)
        assert exhausted.value.code is ErrorCode.REPLAY_MISMATCH


@pytest.mark.parametrize("predecoded", [False, True])
def test_gzip_round_trip_never_pairs_decoded_body_with_gzip_header(
    tmp_path: Path, predecoded: bool
) -> None:
    compressed = gzip.compress(b'{"code":"0","data":[]}')
    response = (
        httpx.Response(200, headers={"content-encoding": "gzip"}, content=compressed)
        if predecoded
        else httpx.Response(
            200, headers={"content-encoding": "gzip"}, stream=httpx.ByteStream(compressed)
        )
    )
    store = make_store(tmp_path)
    record_response(store, response=response)
    with httpx.Client(transport=ReplayTransport(store, "okx"), trust_env=False) as client:
        replayed = client.get(OKX_URL)
    assert replayed.content == b'{"code":"0","data":[]}'
    if not predecoded:
        assert replayed.headers["content-encoding"] == "gzip"


def test_credentials_are_omitted_and_do_not_change_request_matching(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    headers = {"authorization": "Bearer secret-token", "cookie": "session=secret-cookie"}
    headers["x-api-key"] = "secret-api-key"
    with httpx.Client(
        transport=RecordingTransport(
            store, "private", httpx.MockTransport(lambda _: httpx.Response(200, content=b"ok"))
        ),
        trust_env=False,
    ) as client:
        client.get(OKX_URL, headers=headers)
    original = next((tmp_path / "cassettes").glob("*.json")).read_text(encoding="utf-8")
    assert "secret-token" not in original
    assert "secret-cookie" not in original
    assert "secret-api-key" not in original
    with httpx.Client(transport=ReplayTransport(store, "private"), trust_env=False) as client:
        assert client.get(OKX_URL).content == b"ok"


def test_plain_response_preserves_duplicate_headers_and_content_length(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    record_response(
        store,
        response=httpx.Response(
            200,
            headers=[("x-item", "one"), ("x-item", "two"), ("content-length", "2")],
            content=b"ok",
        ),
    )
    with httpx.Client(transport=ReplayTransport(store, "okx"), trust_env=False) as client:
        response = client.get(OKX_URL)
    assert response.headers.get_list("x-item") == ["one", "two"]
    assert response.headers["content-length"] == "2"


def test_duplicate_content_header_order_changes_the_request_fingerprint(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    headers = [("content-encoding", "gzip"), ("content-encoding", "br")]
    with httpx.Client(
        transport=RecordingTransport(
            store, "encoded", httpx.MockTransport(lambda _: httpx.Response(200, content=b"ok"))
        ),
        trust_env=False,
    ) as client:
        client.post(DSH_URL, content=b"encoded", headers=headers)
    with httpx.Client(transport=ReplayTransport(store, "encoded"), trust_env=False) as client:
        with pytest.raises(CoreError) as caught:
            client.post(DSH_URL, content=b"encoded", headers=list(reversed(headers)))
        assert caught.value.code is ErrorCode.REPLAY_MISMATCH
        assert client.post(DSH_URL, content=b"encoded", headers=headers).content == b"ok"


def test_url_basic_auth_credentials_are_removed_from_original_and_fingerprint(
    tmp_path: Path,
) -> None:
    store = make_store(tmp_path)
    with httpx.Client(
        transport=RecordingTransport(
            store, "basic", httpx.MockTransport(lambda _: httpx.Response(200, content=b"ok"))
        ),
        trust_env=False,
    ) as client:
        client.get("https://secret-user:secret-password@offline.invalid/private")
    original = next((tmp_path / "cassettes").glob("*.json")).read_text(encoding="utf-8")
    assert "secret-user" not in original
    assert "secret-password" not in original
    with httpx.Client(transport=ReplayTransport(store, "basic"), trust_env=False) as client:
        assert client.get("https://offline.invalid/private").content == b"ok"


def test_stream_read_timeout_is_recorded_and_response_is_closed(tmp_path: Path) -> None:
    class TimeoutStream(httpx.SyncByteStream):
        closed = False

        def __iter__(self) -> Iterator[bytes]:
            yield b"partial"
            raise httpx.ReadTimeout("stream timed out")

        def close(self) -> None:
            self.closed = True

    stream = TimeoutStream()
    store = make_store(tmp_path)
    with httpx.Client(
        transport=RecordingTransport(
            store, "stream", httpx.MockTransport(lambda _: httpx.Response(200, stream=stream))
        ),
        trust_env=False,
    ) as client:
        with pytest.raises(httpx.ReadTimeout, match="stream timed out"):
            client.get(OKX_URL)
    assert stream.closed
    with httpx.Client(transport=ReplayTransport(store, "stream"), trust_env=False) as client:
        with pytest.raises(httpx.ReadTimeout, match="stream timed out"):
            client.get(OKX_URL)


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE cassettes SET request_fingerprint = 'changed'",
        "DELETE FROM cassettes",
        "INSERT OR REPLACE INTO cassettes SELECT * FROM cassettes",
    ],
)
def test_sql_cannot_update_delete_or_replace_recordings(tmp_path: Path, sql: str) -> None:
    store = make_store(tmp_path)
    record_response(store)
    with closing(sqlite3.connect(tmp_path / "nested" / "recordings.sqlite3")) as connection:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(sql)
        connection.rollback()
    with httpx.Client(transport=ReplayTransport(store, "okx"), trust_env=False) as client:
        assert client.get(OKX_URL).status_code == 200


def test_alembic_creates_the_same_append_only_table_used_by_store(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[3]
    config = Config(str(root / "migrations_v3" / "alembic.ini"))
    path = tmp_path / "migrated.sqlite3"
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{path.as_posix()}")
    command.upgrade(config, "head")
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='cassettes'"
        ).fetchone() == ("cassettes",)
    store = CassetteStore(path, tmp_path / "cassettes")
    record_response(store)
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("SELECT sequence FROM cassettes").fetchall() == [(0,)]
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("DELETE FROM cassettes")
