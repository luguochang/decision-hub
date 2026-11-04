"""Run only the real evolution launch AST with process/readiness boundaries captured."""
from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LAUNCHER = ROOT / "infra/dsh/run-product.ps1"
PWSH = shutil.which("pwsh")


def quote(value: Path) -> str:
    return "'" + str(value).replace("'", "''") + "'"


EVOLUTION_LAUNCH_SCRIPT = (
    r"""
$ErrorActionPreference = 'Stop'
$errors = @()
$ast = [Management.Automation.Language.Parser]::ParseFile(__LAUNCHER__, [ref]$null, [ref]$errors)
if ($errors.Count) { throw $errors[0] }
$start = $ast.Find({ param($n)
    $n -is [Management.Automation.Language.AssignmentStatementAst] -and
    $n.Left.Extent.Text -eq '$evolutionWorkerProcess'
}, $true)
$wait = $ast.Find({ param($n)
    $n -is [Management.Automation.Language.CommandAst] -and
    $n.GetCommandName() -eq 'Wait-ResearchWorkerReady' -and
    @($n.CommandElements | Where-Object {
        $_ -is [Management.Automation.Language.StringConstantExpressionAst] -and
        $_.Value -eq 'hub-evolution-worker'
    }).Count -eq 1
}, $true)
if (-not $start -or -not $wait) { throw 'evolution launch/readiness AST missing' }
$container = $start.Parent.Parent
if ($container -is [Management.Automation.Language.IfStatementAst]) {
    if ($wait.Extent.StartOffset -lt $container.Extent.StartOffset -or
        $wait.Extent.EndOffset -gt $container.Extent.EndOffset) {
        throw 'evolution readiness escaped launch policy'
    }
    $fragment = $container.Extent.Text
} else {
    $fragment = $start.Extent.Text + "`n" + $wait.Parent.Extent.Text
}
function Start-ProductProcess {
    param($Name, $FilePath, $ArgumentList, $Environment, $Marker)
    if ($Name -ne 'evolution-worker') { throw 'unrelated process reached' }
    $script:events.Add(@{ kind='start'; name=$Name; arguments=$ArgumentList;
        environment=$Environment; marker=$Marker })
    return [pscustomobject]@{ Name=$Name; Id=123 }
}
function Wait-ResearchWorkerReady {
    param($Process, $Url, $ServiceId)
    $script:events.Add(@{ kind='wait'; name=$Process.Name; url=$Url; service_id=$ServiceId })
}
$results = @{}
foreach ($case in @(
    @{ name='dev_off'; dev=$true; llm='0' },
    @{ name='dev_on'; dev=$true; llm='1' },
    @{ name='dev_unset'; dev=$true; llm=$null },
    @{ name='formal_off'; dev=$false; llm='0' }
)) {
    $DevelopmentMode = $case.dev
    if ($null -eq $case.llm) { Remove-Item Env:DECISION_HUB_LLM_ENABLED """
    r"""-ErrorAction SilentlyContinue }
    else { $env:DECISION_HUB_LLM_ENABLED = $case.llm }
    $common = @{ COMMON_SENTINEL='preserved' }
    $searchEnvironment = @{ SEARCH_SENTINEL='preserved' }
    $supervisorEntry = [pscustomobject]@{ state='starting' }
    $uv = 'never-executed-uv'
    $ApiPort = 18047
    $script:events = [System.Collections.Generic.List[object]]::new()
    $messages = @(& ([scriptblock]::Create($fragment)) 6>&1 | ForEach-Object { [string]$_ })
    $results[$case.name] = @{ events=@($script:events.ToArray()); messages=$messages; """
    r"""supervisor=$supervisorEntry }
}
$results | ConvertTo-Json -Depth 12 -Compress
"""
)


def launch_cases() -> dict[str, dict]:
    script = EVOLUTION_LAUNCH_SCRIPT.replace("__LAUNCHER__", quote(LAUNCHER))
    result = subprocess.run(
        [str(PWSH), "-NoProfile", "-NonInteractive", "-Command", script],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=25,
        check=False,
    )
    if result.returncode:
        raise AssertionError(result.stdout + result.stderr)
    return json.loads(result.stdout)


@unittest.skipUnless(PWSH, "PowerShell 7 required")
class EvolutionLaunchPolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.cases = launch_cases()

    def test_development_explicit_off_skips_start_and_wait_and_reports_disabled(self) -> None:
        result = self.cases["dev_off"]
        self.assertEqual(
            result["events"], [], "explicit development LLM opt-out must skip evolution"
        )
        self.assertEqual(result["supervisor"]["disabled_roles"], ["evolution"])
        self.assertTrue(any("EVOLUTION_WORKER=disabled" in line for line in result["messages"]))

    def test_other_modes_preserve_evolution_llm_enable_and_readiness(self) -> None:
        for mode in ("dev_on", "dev_unset", "formal_off"):
            with self.subTest(mode=mode):
                result = self.cases[mode]
                self.assertNotIn("disabled_roles", result["supervisor"])
                self.assertEqual([event["kind"] for event in result["events"]], ["start", "wait"])
                start, wait = result["events"]
                self.assertEqual(start["name"], "evolution-worker")
                self.assertEqual(start["environment"]["DECISION_HUB_LLM_ENABLED"], "1")
                self.assertEqual(start["environment"]["COMMON_SENTINEL"], "preserved")
                self.assertEqual(start["environment"]["SEARCH_SENTINEL"], "preserved")
                self.assertEqual(
                    start["arguments"],
                    ["run", "python", "-m", "apps.hub_worker.main", "--role", "evolution",
                     "--interval", "10"],
                )
                self.assertEqual(start["marker"], "apps.hub_worker.main --role evolution")
                self.assertEqual(
                    wait,
                    {"kind": "wait", "name": "evolution-worker",
                     "url": "http://127.0.0.1:18047/v1/operations",
                     "service_id": "hub-evolution-worker"},
                )


if __name__ == "__main__":
    unittest.main()
