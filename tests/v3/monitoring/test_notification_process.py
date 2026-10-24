import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from apps.worker_v3.notifier_main import main
from packages.core_v3.monitoring.notification_worker import LEADER_KEY
from packages.core_v3.research.run_lock import run_lock

PROBE = """
import sys
from pathlib import Path
from packages.core_v3.errors import CoreError
from packages.core_v3.monitoring.notification_worker import LEADER_KEY
from packages.core_v3.research.run_lock import run_lock
try:
 with run_lock(Path(sys.argv[1]),LEADER_KEY): print('acquired',flush=True)
except CoreError:
 print('locked',flush=True); sys.exit(3)
"""


def probe(database: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", PROBE, str(database)],
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )


def test_notifier_os_lock_excludes_second_process_but_is_independent_of_monitor_and_research(
    tmp_path: Path,
) -> None:
    database = tmp_path / "notification.sqlite3"
    with run_lock(database, LEADER_KEY):
        assert probe(database).returncode == 3
    with (
        run_lock(database, "worker:condition-monitors:v1"),
        run_lock(database, "worker:research-requests"),
    ):
        recovered = probe(database)
        assert recovered.returncode == 0 and recovered.stdout.strip() == "acquired"


def test_cli_requires_explicit_database_and_profile_before_any_runtime_is_built() -> None:
    with pytest.raises(SystemExit) as missing:
        main([])
    assert missing.value.code == 2


def test_cli_unexpected_transport_error_does_not_print_credential_message(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    token = "synthetic_PRIVATE_failure_credential"
    with patch("apps.worker_v3.notifier_main.build_worker", side_effect=RuntimeError(token)):
        assert (
            main(
                [
                    "--db",
                    str(tmp_path / "explicit.sqlite3"),
                    "--profiles",
                    str(tmp_path / "explicit.json"),
                ]
            )
            == 1
        )
    captured = capsys.readouterr()
    assert token not in caplog.text + captured.out + captured.err
