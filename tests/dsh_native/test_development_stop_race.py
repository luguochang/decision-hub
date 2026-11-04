"""Run the stop script across an owner-exit race without launching product services."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PWSH = os.environ.get(
    "LIFECYCLE_PWSH",
    shutil.which("pwsh")
    or str(Path.home() / ".cache/codex-runtimes/codex-primary-runtime/dependencies"
           / "native/powershell/pwsh.exe"),
)
pytestmark = pytest.mark.skipif(not Path(PWSH).is_file(), reason="PowerShell 7 required")


DRIVER = r'''param([string]$Repository, [string]$Scenario)
$ErrorActionPreference = 'Stop'
$global:StopRacePhase = 'alive'
$global:StopRaceOwnerReads = 0
$global:StopRaceKills = 0
function Get-Process {
    [CmdletBinding()]param([int]$Id)
    if ($global:StopRacePhase -in @('absent','new_launch')) { return }
    if ($global:StopRacePhase -eq 'unknown') { throw 'test_process_access_denied' }
    $ticks = if ($global:StopRacePhase -eq 'reused') { 200 } else { 100 }
    $process = [pscustomobject]@{StartTime=[datetime]::new($ticks,[DateTimeKind]::Utc)}
    $process | Add-Member ScriptMethod Kill { $global:StopRaceKills++; throw 'unowned_kill' }
    return $process
}
function Get-CimInstance {
    [CmdletBinding()]param([string]$ClassName, [string]$Filter, $Property)
    if (-not $Filter) { return @() }
    if ($Property) { return @() }
    $global:StopRaceOwnerReads++
    $command = 'pwsh -File "' + (Join-Path $Repository 'infra/dsh/run-product.ps1') +
        '" -DevelopmentMode -DevelopmentRoot data/development/one'
    if ($global:StopRaceOwnerReads -eq 2) {
        $global:StopRacePhase = $Scenario
        if ($Scenario -eq 'alive_wrong_command') {
            $command = $command.Replace('run-product.ps1','foreign.ps1')
        }
        if ($Scenario -eq 'new_launch') {
            $path = Join-Path $Repository 'data/development/one/runtime/supervisor.json'
            @{pid=702;started_ticks='200';launch_id='new';state='running'} |
                ConvertTo-Json | Set-Content -LiteralPath $path -Encoding utf8
        }
    }
    [pscustomobject]@{CommandLine=$command;ProcessId=701;ParentProcessId=0}
}
$code = $null
try {
    & (Join-Path $Repository 'infra/dsh/stop-dev.ps1') `
        -DevelopmentRoot data/development/one -GraceSeconds 0
} catch { $code=$_.Exception.Message }
$runtime = Join-Path $Repository 'data/development/one/runtime'
@{error=$code;owner_reads=$global:StopRaceOwnerReads;kills=$global:StopRaceKills;
  requested=(Test-Path -LiteralPath (Join-Path $runtime 'stop.request'));
  receipt=(Test-Path -LiteralPath (Join-Path $runtime 'stop-receipt.json'))} |
    ConvertTo-Json -Compress
'''


@pytest.mark.parametrize(
    "scenario,stopped,error",
    [
        ("absent", True, None),
        ("reused", True, None),
        ("alive_wrong_command", False, "development_supervisor_identity_invalid"),
        ("unknown", False, "test_process_access_denied"),
        ("new_launch", False, "development_launch_changed_state_preserved"),
    ],
)
def test_post_grace_owner_verification_race_keeps_exact_identity_guards(
    tmp_path: Path, scenario: str, stopped: bool, error: str | None,
) -> None:
    # Break caught: a verified owner exiting during refresh prevents a terminal
    # receipt; swallowing that failure for an alive/unknown owner is also a bug.
    controls = tmp_path / "infra/dsh"
    controls.mkdir(parents=True)
    for name in ("stop-dev.ps1", "development-runtime.ps1", "product-processes.ps1",
                 "development-watchdog.ps1"):
        shutil.copyfile(ROOT / "infra/dsh" / name, controls / name)
    runtime = tmp_path / "data/development/one/runtime"
    runtime.mkdir(parents=True)
    supervisor = {
        "pid": 701, "started_ticks": "100", "launch_id": "original",
        "state": "running", "development_root": str(runtime.parent),
    }
    original = json.dumps(supervisor)
    (runtime / "supervisor.json").write_text(original, encoding="utf-8")
    (runtime / "processes.json").write_text("[]", encoding="utf-8")
    driver = tmp_path / "driver.ps1"
    driver.write_text(
        DRIVER,
        encoding="utf-8", newline="\n",
    )
    result = subprocess.run(
        [PWSH, "-NoProfile", "-NonInteractive", "-File", str(driver),
         "-Repository", str(tmp_path), "-Scenario", scenario],
        capture_output=True, text=True, encoding="utf-8", timeout=20, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    observed = json.loads(result.stdout.splitlines()[-1])
    assert observed == {
        "error": error, "owner_reads": 2, "kills": 0,
        "requested": True, "receipt": stopped,
    }
    saved = json.loads((runtime / "supervisor.json").read_text(encoding="utf-8-sig"))
    assert saved["launch_id"] == ("new" if scenario == "new_launch" else "original")
    if stopped:
        assert saved["state"] == "stopped"
        receipt = json.loads((runtime / "stop-receipt.json").read_text(encoding="utf-8-sig"))
        assert receipt["launch_id"] == "original" and receipt["state"] == "stopped"
    elif scenario != "new_launch":
        assert (runtime / "supervisor.json").read_text(encoding="utf-8") == original
