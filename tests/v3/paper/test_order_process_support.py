"""真实隔离子进程只执行给定合成候选，不访问网络或其他库。"""

import os
import subprocess
import sys
from pathlib import Path

import pydantic

from packages.core_v3.paper.fill_records import FrozenFillCandidate

CHILD = r"""
import json,os,sys,time
from datetime import datetime
from pathlib import Path
sys.path[:0]=[sys.argv[1],sys.argv[2]]
from packages.core_v3.paper.account import PaperAccountStore
from packages.core_v3.paper.order import OrderService
from packages.core_v3.paper.execution import OrderExecutor
from packages.core_v3.paper.fill_records import FrozenFillCandidate
from packages.core_v3.paper import storage
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.reporting.storage import ReportStore
db,originals,reports,candidate,signal,go=map(Path,sys.argv[3:9]);mode=sys.argv[9]
def audit(event,args):
 if event in {'socket.connect','socket.getaddrinfo'}:raise AssertionError('no network')
 if event=='sqlite3.connect':
  actual=Path(str(args[0]).split('?')[0].removeprefix('file:')).resolve()
  if actual!=db.resolve():raise AssertionError('wrong DB')
sys.addaudithook(audit)
request=FrozenFillCandidate.model_validate_json(candidate.read_bytes())
clock=lambda:request.as_of
accounts=PaperAccountStore(db,clock=clock)
service=OrderService(accounts,artifacts=ArtifactStore(db,originals),reports=ReportStore(db,reports),clock=clock)
def pause():
 with signal.open('w',encoding='utf-8') as stream:
  json.dump({'pid':os.getpid(),'mode':mode},stream);stream.flush();os.fsync(stream.fileno())
 while not go.exists():time.sleep(.02)
if mode=='before_commit':
 original=storage.connect
 def paused(path):
  connection=original(path)
  connection.set_trace_callback(lambda sql:pause() if sql=='COMMIT' else None)
  return connection
 storage.connect=paused
elif mode=='race':pause()
result=OrderExecutor(service).apply(request)
if mode=='after_commit':pause()
print(result.model_dump_json(),flush=True)
"""


def start_child(
    db: Path,
    originals: Path,
    reports: Path,
    candidate: FrozenFillCandidate,
    signal: Path,
    go: Path,
    mode: str,
) -> subprocess.Popen[str]:
    root = Path(__file__).resolve().parents[3]
    payload = signal.with_suffix(".candidate.json")
    payload.write_text(candidate.model_dump_json(), encoding="utf-8")
    site_packages = Path(pydantic.__file__).resolve().parents[1]
    executable = str(getattr(sys, "_base_executable", sys.executable))
    return subprocess.Popen(
        [
            executable,
            "-B",
            "-c",
            CHILD,
            str(root),
            str(site_packages),
            str(db),
            str(originals),
            str(reports),
            str(payload),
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
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )
