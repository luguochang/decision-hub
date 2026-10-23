"""按研究加进程级文件锁；保留锁文件使接管与旧持有者共享同一文件。"""

import hashlib
import os
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO

from packages.core_v3.errors import CoreError, ErrorCode


def _change_lock(file: BinaryIO, *, acquire: bool) -> None:
    file.seek(0)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK if acquire else msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB if acquire else fcntl.LOCK_UN)


@contextmanager
def run_lock(db_path: Path, run_id: str) -> Generator[None, None, None]:
    directory = db_path.resolve().parent / "locks"
    directory.mkdir(parents=True, exist_ok=True)
    name = hashlib.sha256(run_id.encode("utf-8")).hexdigest() + ".lock"
    with (directory / name).open("a+b") as file:
        if file.tell() == 0:
            file.write(b"\0")
            file.flush()
        try:
            _change_lock(file, acquire=True)
        except OSError as error:
            raise CoreError(
                ErrorCode.STAGE_TRANSITION_INVALID,
                "该研究已有工作进程执行，请等待或在原进程退出后恢复。",
                run_id=run_id,
                reason="run_locked",
            ) from error
        try:
            yield
        finally:
            _change_lock(file, acquire=False)
