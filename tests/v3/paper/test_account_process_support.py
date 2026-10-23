"""真实子进程只连接给定临时 SQLite；不用 Windows venv redirector 代替实际进程。"""

import os
import subprocess
import sys
import time
from pathlib import Path

import pydantic

CHILD = r"""
import json, os, sys, time
from datetime import UTC, datetime
from pathlib import Path
sys.path[:0] = [sys.argv[1], sys.argv[2]]
from packages.core_v3.paper.account import PaperAccountStore
from packages.core_v3.paper import storage
path, signal, go, mode = Path(sys.argv[3]), Path(sys.argv[4]), Path(sys.argv[5]), sys.argv[6]
def only_this_database(event, args):
    if event in {"socket.connect", "socket.getaddrinfo"}:
        raise AssertionError("PRIVATE_PREPARATION forbids network")
    if event == "sqlite3.connect" and Path(args[0]).resolve() != path.resolve():
        raise AssertionError("non-fixture database access")
sys.addaudithook(only_this_database)
store = PaperAccountStore(path, clock=lambda: datetime(2026, 1, 1, 12, tzinfo=UTC))
def signal_and_wait():
    with signal.open("w", encoding="utf-8") as file:
        json.dump({"pid": os.getpid(), "mode": mode}, file)
        file.flush(); os.fsync(file.fileno())
    while not go.exists():
        time.sleep(0.02)
if mode == "before_commit":
    original = storage.connect
    def paused_connect(db_path):
        db = original(db_path)
        db.set_trace_callback(lambda sql: signal_and_wait() if sql == "COMMIT" else None)
        return db
    storage.connect = paused_connect
elif mode == "race":
    signal_and_wait()
result = store.create_account("paper", command_id="create-paper")
if mode == "after_commit":
    signal_and_wait()
print(result.model_dump_json(), flush=True)
"""


def start_child(path: Path, signal: Path, go: Path, mode: str) -> subprocess.Popen[str]:
    root = Path(__file__).resolve().parents[3]
    site_packages = Path(pydantic.__file__).resolve().parents[1]
    executable = str(getattr(sys, "_base_executable", sys.executable))
    return subprocess.Popen(
        [
            executable,
            "-c",
            CHILD,
            str(root),
            str(site_packages),
            str(path),
            str(signal),
            str(go),
            mode,
        ],
        cwd=root,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )


def wait_signal(signal: Path, process: subprocess.Popen[str]) -> None:
    deadline = time.monotonic() + 15
    while not signal.exists() and time.monotonic() < deadline:
        if process.poll() is not None:
            out, error = process.communicate()
            raise AssertionError(f"child exited before signal: {out} {error}")
        time.sleep(0.02)
    assert signal.is_file(), "actual child never reached the transaction boundary"


def stop_child(process: subprocess.Popen[str]) -> None:
    if process.poll() is None:
        process.kill()
    process.wait(timeout=10)
