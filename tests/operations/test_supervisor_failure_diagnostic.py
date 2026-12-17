"""Extract only diagnostic/catch blocks; use temp files and mocked cleanup."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest


SCRIPT = r'''
param($Source, $Helper, $Directory, $Scenario)
$ErrorActionPreference = 'Stop'
if ($Scenario -like '*_warning_stop') { $WarningPreference = 'Stop' }
$tokens = $null; $parseErrors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($Source, [ref]$tokens, [ref]$parseErrors)
if ($parseErrors.Count) { throw 'test_supervisor_source_parse_failed' }
. $Helper
foreach ($name in @('Get-ProductSupervisorExceptionClass', 'Write-ProductSupervisorFailure')) {
    $function = $ast.Find({ param($node)
        $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -ceq $name
    }, $true)
    if (-not $function) { throw 'test_supervisor_function_missing' }
    . ([scriptblock]::Create($function.Extent.Text))
}
$script:originalWriter = (Get-Command Write-ProductJson).ScriptBlock
function Write-ProductJson {
    param([string]$Path, $Value)
    if ($Scenario -like '*diag_fail*' -and $Path.EndsWith('supervisor-failure.json')) {
        throw [System.IO.IOException]::new('SECRET_DIAGNOSTIC_SQL_COMMAND_TOKEN')
    }
    if ($Scenario -like 'supervision_state_fail*' -and $Path.EndsWith('supervisor.json')) {
        throw [System.IO.IOException]::new('SECRET_STATE_SQL_COMMAND_TOKEN')
    }
    & $script:originalWriter -Path $Path -Value $Value
}
$runtimeDir = $Directory
$supervisorFile = Join-Path $Directory 'supervisor.json'
$launchId = '20261010T145337206Z'
$supervisorPhase = if ($Scenario -like 'startup*') { 'startup' } else { 'supervision' }
$supervisorEntry = [pscustomobject]@{state='running';launch_id=$launchId}
$checkpointState = [pscustomobject]@{
    degraded=$false;failure_count=0;next_retry_at=$null;last_error=$null;last_failure_at=$null
}
$script:Stopped = 0; $script:Disposed = $false
$started = [System.Collections.Generic.List[object]]::new()
$started.Add([pscustomobject]@{name='fixture-owned-process'})
$ownership = [pscustomobject]@{}
$ownership | Add-Member -MemberType ScriptMethod -Name Dispose -Value { $script:Disposed = $true }
function Stop-ProductProcessTree { param($Entry) $script:Stopped++ }
function Resolve-ProductPendingBirths { param([switch]$Force) return $true }
$original = [System.InvalidOperationException]::new('SECRET_ORIGINAL_SQL_COMMAND_TOKEN_LOCALS')
if ($Scenario -eq 'unknown_record') { $original = [System.DllNotFoundException]::new('SECRET_PRIVATE_CLASS') }
if ($Scenario -in @('record', 'unknown_record')) {
    $record = [System.Management.Automation.ErrorRecord]::new($original, 'test_fixture',
        [System.Management.Automation.ErrorCategory]::NotSpecified, $null)
    Write-ProductSupervisorFailure -Path (Join-Path $Directory 'supervisor-failure.json') `
        -ErrorRecord $record -LaunchId $launchId -Phase $supervisorPhase
} else {
    $main = $ast.Find({ param($node)
        $node -is [System.Management.Automation.Language.TryStatementAst] -and
        $node.Body.Extent.Text.Contains('$common = @{')
    }, $true)
    if (-not $main -or $main.CatchClauses.Count -ne 1) { throw 'test_supervisor_main_catch_missing' }
    $controlled = 'try { throw $original } catch ' + $main.CatchClauses[0].Body.Extent.Text +
        ' finally ' + $main.Finally.Extent.Text
    $caught = $null
    try { . ([scriptblock]::Create($controlled)) } catch { $caught = $_ }
    if (-not $caught -or -not [object]::ReferenceEquals($caught.Exception.GetBaseException(), $original)) {
        throw 'test_supervisor_original_error_replaced'
    }
    if ($script:Stopped -ne 1 -or -not $script:Disposed) { throw 'test_supervisor_cleanup_not_run' }
    $expected = if ($supervisorPhase -ceq 'startup') { 'startup_failed' } else { 'supervision_failed' }
    if ($supervisorEntry.state -cne $expected) { throw 'test_supervisor_failure_phase_wrong' }
    if ($Scenario -like 'supervision_state_fail*' -and
        (-not $checkpointState.degraded -or $checkpointState.failure_count -ne 1 -or
         $checkpointState.last_error -cne 'product_state_storage_unavailable')) {
        throw 'test_supervisor_checkpoint_policy_lost'
    }
}
$diagnosticPath = Join-Path $Directory 'supervisor-failure.json'
$diagnostic = $null
if (Test-Path -LiteralPath $diagnosticPath) {
    $raw = [System.IO.File]::ReadAllText($diagnosticPath)
    if ([System.Text.Encoding]::UTF8.GetByteCount($raw) -gt 1024 -or $raw.Contains('SECRET')) {
        throw 'test_supervisor_diagnostic_exposed_private_text'
    }
    $diagnostic = $raw | ConvertFrom-Json
    if (@($diagnostic.PSObject.Properties.Name).Count -ne 5 -or
        $diagnostic.launch_id -cne $launchId -or $diagnostic.phase -cne $supervisorPhase -or
        $raw -cnotmatch '"occurred_at"\s*:\s*"[0-9T:.+-]+Z"') { throw 'test_supervisor_diagnostic_shape_wrong' }
}
@{passed=$true;scenario=$Scenario;diagnostic=$diagnostic;stopped=$script:Stopped;
  disposed=$script:Disposed;checkpoint_degraded=$checkpointState.degraded} | ConvertTo-Json -Depth 4 -Compress
'''


@pytest.mark.parametrize("scenario", ["record", "unknown_record", "startup_diag_fail",
    "supervision_diag_fail", "supervision_state_fail", "startup_diag_fail_warning_stop",
    "supervision_diag_fail_warning_stop", "supervision_state_fail_warning_stop"])
def test_supervisor_diagnostic_and_original_failure_survive(tmp_path, scenario):
    shell = shutil.which("pwsh") or shutil.which("powershell")
    assert shell is not None
    dev = Path(__file__).resolve().parents[2]
    script = tmp_path / "control.ps1"
    script.write_text(SCRIPT, encoding="utf-8")
    result = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-File", str(script),
        str(dev / "infra/dsh/run-product.ps1"), str(dev / "infra/dsh/product-processes.ps1"),
        str(tmp_path), scenario], text=True, capture_output=True, timeout=20)
    assert result.returncode == 0, result.stderr
    assert "SECRET" not in result.stdout + result.stderr
    line = next(line for line in reversed(result.stdout.splitlines()) if line.startswith("{"))
    outcome = json.loads(line)
    assert outcome["passed"] is True
    if "diag_fail" in scenario:
        assert outcome["diagnostic"] is None
    else:
        expected = "unknown" if scenario == "unknown_record" else "InvalidOperationException"
        assert outcome["diagnostic"]["exception_class"] == expected
