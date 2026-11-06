"""Execute the launcher's routing boundary without starting managed services."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$case = $env:DSH_TEST_PROXY_CASE | ConvertFrom-Json -AsHashtable
$repoRoot = $env:DSH_TEST_REPOSITORY
$searchEnvironment = $case.search
$tokens = $null; $errors = $null
$ast = [Management.Automation.Language.Parser]::ParseFile(
    $env:DSH_TEST_LAUNCHER, [ref]$tokens, [ref]$errors)
if ($errors.Count) { throw 'launcher_parse_failed' }
$statements = @($ast.EndBlock.Statements)
$start = @($statements | Where-Object {
    $_ -is [Management.Automation.Language.AssignmentStatementAst] -and
    $_.Left.Extent.Text -eq '$modelTransportEnvironment'
})
if ($start.Count -ne 1) { throw 'launcher_transport_boundary_missing' }
$boundary = @($statements | Where-Object {
    $_.Extent.StartOffset -gt $start[0].Extent.StartOffset -and
    $_ -is [Management.Automation.Language.TryStatementAst]
})[0]
$selected = @($statements | Where-Object {
    $_.Extent.StartOffset -ge $start[0].Extent.StartOffset -and
    $_.Extent.EndOffset -le $boundary.Extent.StartOffset
})
. ([scriptblock]::Create(($selected | ForEach-Object { $_.Extent.Text }) -join "`n"))
$common = @{}
# These are the actual child environment expressions used by the launcher.
$dsh = $common + $searchEnvironment + $modelTransportEnvironment
$mcp = $common + $searchEnvironment
$public = @{}
if ($case.search.ContainsKey('DECISION_HUB_PUBLIC_HTTP_PROXY')) {
    $public['DECISION_HUB_PUBLIC_HTTP_PROXY'] = $case.search['DECISION_HUB_PUBLIC_HTTP_PROXY']
}
$api = $common
$realtime = $common + $public
$probe = @'
import json, os, urllib.request
urllib.request.getproxies_registry = lambda: {'https': 'http://registry.fixture.invalid:9000'}
names = ['HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'NO_PROXY', 'DECISION_HUB_MODEL_HTTP_PROXY']
print(json.dumps({'standard': {k:os.environ.get(k) for k in names},
                  'selected':urllib.request.getproxies()}))
'@
$python = & $env:DSH_TEST_PYTHON -B -c $probe | ConvertFrom-Json -AsHashtable
if ($LASTEXITCODE -ne 0) { throw 'python_proxy_probe_failed' }
@{ dsh=$dsh; mcp=$mcp; api=$api; realtime=$realtime; python=$python
   process_model=[Environment]::GetEnvironmentVariable('DECISION_HUB_MODEL_HTTP_PROXY', 'Process')
} | ConvertTo-Json -Depth 8 -Compress
"""


def run_boundary(inherited=None, search=None, standard=None):
    repo = Path(os.environ.get("DSH_TEST_REPOSITORY", Path(__file__).resolve().parents[2]))
    launcher = Path(os.environ.get("DSH_TEST_LAUNCHER", repo / "infra/dsh/run-product.ps1"))
    environment = {k: v for k, v in os.environ.items() if not k.lower().endswith("_proxy")}
    environment.update(standard or {})
    if inherited is not None:
        environment["DECISION_HUB_MODEL_HTTP_PROXY"] = inherited
    environment.update(
        DSH_TEST_PROXY_CASE=json.dumps({"search": search or {}}),
        DSH_TEST_REPOSITORY=str(repo),
        DSH_TEST_LAUNCHER=str(launcher),
        DSH_TEST_PYTHON=sys.executable,
    )
    result = subprocess.run(
        [shutil.which("pwsh"), "-NoProfile", "-NonInteractive", "-Command", SCRIPT],
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.lstrip("\ufeff"))


@pytest.mark.skipif(sys.platform != "win32", reason="Windows registry proxy inheritance")
@pytest.mark.parametrize(
    ("inherited", "search", "expected"),
    [
        ("direct", {}, "direct"),
        (
            "http://inherited.fixture.invalid:9001",
            {"DECISION_HUB_MODEL_HTTP_PROXY": "direct"},
            "direct",
        ),
        ("direct", {"DECISION_HUB_MODEL_HTTP_PROXY": ""}, ""),
        (None, {}, None),
    ],
)
def test_model_route_is_only_available_to_dsh(inherited, search, expected):
    result = run_boundary(inherited, search)
    assert result["process_model"] is None
    for child in ("mcp", "api", "realtime"):
        assert "DECISION_HUB_MODEL_HTTP_PROXY" not in result[child]
    if expected is None:
        assert "DECISION_HUB_MODEL_HTTP_PROXY" not in result["dsh"]
    else:
        assert result["dsh"]["DECISION_HUB_MODEL_HTTP_PROXY"] == expected
    assert result["python"]["selected"] == {"https": "http://registry.fixture.invalid:9000"}


@pytest.mark.skipif(sys.platform != "win32", reason="Windows registry proxy inheritance")
def test_model_route_preserves_explicit_standard_and_public_proxy_values():
    standard = {
        "HTTP_PROXY": "http://http.fixture.invalid:9001",
        "HTTPS_PROXY": "http://https.fixture.invalid:9002",
        "ALL_PROXY": "http://all.fixture.invalid:9003",
        "NO_PROXY": "localhost,127.0.0.1",
    }
    result = run_boundary(
        "direct", {"DECISION_HUB_PUBLIC_HTTP_PROXY": "http://public.fixture.invalid:9004"}, standard
    )
    assert result["process_model"] is None
    assert result["python"]["standard"] == {**standard, "DECISION_HUB_MODEL_HTTP_PROXY": None}
    assert result["python"]["selected"] == {
        "http": standard["HTTP_PROXY"],
        "https": standard["HTTPS_PROXY"],
        "all": standard["ALL_PROXY"],
        "no": standard["NO_PROXY"],
    }
    for child in ("mcp", "realtime", "dsh"):
        assert (
            result[child]["DECISION_HUB_PUBLIC_HTTP_PROXY"] == "http://public.fixture.invalid:9004"
        )
