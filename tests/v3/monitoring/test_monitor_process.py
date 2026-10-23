import subprocess
import sys
from pathlib import Path

from packages.core_v3.research.run_lock import run_lock

from .test_checks import NOW
from .test_evaluator_support import setup

PROBE = """
import sys
from pathlib import Path
from packages.core_v3.errors import CoreError
from packages.core_v3.monitoring.worker import LEADER_KEY
from packages.core_v3.research.run_lock import run_lock
try:
 with run_lock(Path(sys.argv[1]), LEADER_KEY): print('acquired',flush=True)
except CoreError as error:
 print(error.context['reason'],flush=True)
 sys.exit(3)
"""


def probe(database: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", PROBE, str(database)],
        cwd=Path.cwd(),
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )


def test_monitor_os_leader_is_exclusive_but_research_lock_does_not_block_it(tmp_path: Path) -> None:
    store, _view = setup(tmp_path)
    code = """
import sys
from pathlib import Path
from packages.core_v3.monitoring.worker import LEADER_KEY
from packages.core_v3.research.run_lock import run_lock
with run_lock(Path(sys.argv[1]),LEADER_KEY):
 print('ready',flush=True)
 sys.stdin.readline()
"""
    holder = subprocess.Popen(
        [sys.executable, "-c", code, str(store.db_path)],
        cwd=Path.cwd(),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "ready"
        competing = probe(store.db_path)
        assert competing.returncode == 3 and competing.stdout.strip() == "run_locked"
        holder.kill()
        holder.wait(timeout=10)
        with run_lock(store.db_path, "worker:research-requests"):
            recovered = probe(store.db_path)
            assert recovered.returncode == 0 and recovered.stdout.strip() == "acquired"
    finally:
        if holder.poll() is None:
            holder.kill()
            holder.wait(timeout=10)
        for pipe in (holder.stdin, holder.stdout, holder.stderr):
            if pipe is not None:
                pipe.close()


def test_real_monitor_child_tick_progresses_while_research_process_lock_is_held(
    tmp_path: Path,
) -> None:
    store, view = setup(tmp_path)
    code = """
import asyncio,sys
from pathlib import Path
from packages.core_v3.monitoring.storage import MonitorStore
from packages.core_v3.monitoring.worker import MonitorWorker
from packages.core_v3.research.artifacts import ArtifactStore
from tests.v3.monitoring.test_monitor_worker_support import Clock,Source
from tests.v3.monitoring.test_checks import NOW
db=Path(sys.argv[1]); clock=Clock()
store=MonitorStore(db,artifacts=ArtifactStore(db,Path(sys.argv[2])),clock=clock.read)
worker=MonitorWorker(store,Source(store,{0:'81000'}),clock=clock.read)
asyncio.run(worker.tick_once(NOW))
print('checked',flush=True)
"""
    with run_lock(store.db_path, "worker:research-requests"):
        child = subprocess.run(
            [sys.executable, "-c", code, str(store.db_path), str(store.artifacts.directory)],
            cwd=Path.cwd(),
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    assert child.returncode == 0, child.stderr
    assert child.stdout.strip() == "checked"
    assert store.get_check(view.revision.monitor_id, 1, NOW) is not None
