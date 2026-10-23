"""用实际文件锁和独立进程验证研究副作用的串行边界。"""

import subprocess
import sys
from pathlib import Path
from typing import cast

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research.run_lock import run_lock


def test_same_run_is_exclusive_and_reacquirable(db_path: Path) -> None:
    with run_lock(db_path, "synthetic-run"):
        with pytest.raises(CoreError) as caught, run_lock(db_path, "synthetic-run"):
            pytest.fail("同一研究不应获得第二把锁。")
        assert caught.value.code is ErrorCode.STAGE_TRANSITION_INVALID
        assert caught.value.context["reason"] == "run_locked"
        with run_lock(db_path, "another-synthetic-run"):
            pass
    with run_lock(db_path, "synthetic-run"):
        pass


def test_run_id_cannot_escape_lock_directory_and_file_is_retained(db_path: Path) -> None:
    with run_lock(db_path, "../outside:synthetic"):
        files = list((db_path.parent / "locks").iterdir())
        assert len(files) == 1
        lock_path = files[0]
        assert len(lock_path.stem) == 64 and lock_path.suffix == ".lock"
        assert lock_path.parent == db_path.parent / "locks"
    assert lock_path.exists()
    with run_lock(db_path, "../outside:synthetic"):
        assert list(lock_path.parent.iterdir()) == [lock_path]


def test_process_death_releases_real_lock_without_deleting_file(db_path: Path) -> None:
    child_source = (
        "import os,sys; from pathlib import Path; "
        "from packages.core_v3.research.run_lock import run_lock; "
        "guard=run_lock(Path(sys.argv[1]), 'synthetic-child'); guard.__enter__(); "
        "print(os.getpid(), flush=True); sys.stdin.readline()"
    )
    interpreter = cast(str, getattr(sys, "_base_executable", sys.executable))
    process = subprocess.Popen(
        [interpreter, "-c", child_source, str(db_path)],
        cwd=Path(__file__).resolve().parents[3],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert process.stdout is not None
        assert int(process.stdout.readline()) == process.pid
        lock_files = list((db_path.parent / "locks").iterdir())
        with pytest.raises(CoreError), run_lock(db_path, "synthetic-child"):
            pytest.fail("持锁子进程仍存活时不应接管。")
        process.kill()
        assert process.wait(timeout=5) != 0
        with run_lock(db_path, "synthetic-child"):
            assert list((db_path.parent / "locks").iterdir()) == lock_files
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is not None:
                stream.close()
