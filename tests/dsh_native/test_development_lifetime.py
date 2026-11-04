"""Real isolated Windows processes; never start product services or touch tasks."""

import ctypes
import json
import os
import shutil
import subprocess
import time
from ctypes import wintypes
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MODULE = ROOT / "infra/dsh/development-lifetime.ps1"
PWSH = shutil.which("pwsh") or (
    "C:/Users/90603/.cache/codex-runtimes/codex-primary-runtime/"
    "dependencies/native/powershell/pwsh.exe"
)
pytestmark = pytest.mark.skipif(os.name != "nt", reason="real Windows Job Objects")


class NativeProcess:
    """Hold only a process whose creation clock matches our isolated owner receipt."""

    def __init__(self, identity):
        self.api = ctypes.WinDLL("kernel32", use_last_error=True)
        self.api.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        self.api.OpenProcess.restype = wintypes.HANDLE
        self.api.GetProcessTimes.argtypes = [wintypes.HANDLE] + [
            ctypes.POINTER(wintypes.FILETIME)
        ] * 4
        self.api.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        self.api.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        self.api.CloseHandle.argtypes = [wintypes.HANDLE]
        self.handle = self.api.OpenProcess(0x101001, False, identity["pid"])
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        clocks = [wintypes.FILETIME() for _ in range(4)]
        if not self.api.GetProcessTimes(self.handle, *(ctypes.byref(c) for c in clocks)):
            self.close()
            raise ctypes.WinError(ctypes.get_last_error())
        born = clocks[0].dwLowDateTime | clocks[0].dwHighDateTime << 32
        if born != int(identity["born"]):
            self.close()
            raise AssertionError("isolated_child_creation_clock_changed")

    def exited(self, timeout_ms=0):
        return self.api.WaitForSingleObject(self.handle, timeout_ms) == 0

    def close(self):
        if self.handle:
            self.api.CloseHandle(self.handle)
            self.handle = None

    def cleanup(self):
        if self.handle and not self.exited():
            self.api.TerminateProcess(self.handle, 99)
            self.exited(3000)
        self.close()


class JobBasic(ctypes.Structure):
    _fields_ = [("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64),
                ("flags", wintypes.DWORD), ("min_set", ctypes.c_size_t),
                ("max_set", ctypes.c_size_t), ("active", wintypes.DWORD),
                ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD),
                ("scheduling", wintypes.DWORD)]


class JobIo(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint64) for name in
                ("read_ops", "write_ops", "other_ops", "read", "write", "other")]


class JobExtended(ctypes.Structure):
    _fields_ = [("basic", JobBasic), ("io", JobIo), ("process_memory", ctypes.c_size_t),
                ("job_memory", ctypes.c_size_t), ("peak_process", ctypes.c_size_t),
                ("peak_job", ctypes.c_size_t)]


class NativeOuterJob:
    def __init__(self):
        self.api = ctypes.WinDLL("kernel32", use_last_error=True)
        self.api.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        self.api.CreateJobObjectW.restype = wintypes.HANDLE
        self.api.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int,
                                                   ctypes.c_void_p, wintypes.DWORD]
        self.api.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        self.api.CloseHandle.argtypes = [wintypes.HANDLE]
        self.handle = self.api.CreateJobObjectW(None, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        limits = JobExtended()
        limits.basic.flags = 0x2000
        if not self.api.SetInformationJobObject(self.handle, 9, ctypes.byref(limits),
                                               ctypes.sizeof(limits)):
            self.close()
            raise ctypes.WinError(ctypes.get_last_error())

    def assign(self, process):
        if not self.api.AssignProcessToJobObject(self.handle, int(process._handle)):
            raise ctypes.WinError(ctypes.get_last_error())

    def close(self):
        if self.handle:
            self.api.CloseHandle(self.handle)
            self.handle = None


CHILD = r'''
param([string]$ChildReady)
$ErrorActionPreference = 'Stop'
$grand = Start-Process -FilePath (Join-Path $PSHOME 'pwsh.exe') `
    -ArgumentList '-NoProfile -NonInteractive -Command "Start-Sleep -Seconds 45"' `
    -WindowStyle Hidden -PassThru
@{pid=$PID;grand=@{pid=$grand.Id;born=$grand.StartTime.ToFileTimeUtc().ToString()}} |
    ConvertTo-Json -Compress | Set-Content -LiteralPath $ChildReady -Encoding utf8
Start-Sleep -Seconds 45
'''

OWNER = r'''
param([string]$Module,[string]$ChildScript,[string]$Ready,[string]$ChildReady,[string]$Release,[string]$StartGate)
$ErrorActionPreference = 'Stop'
if ($StartGate) {
    $deadline = [datetime]::UtcNow.AddSeconds(12)
    while (-not (Test-Path -LiteralPath $StartGate)) {
        if ([datetime]::UtcNow -gt $deadline) { throw 'isolated_outer_job_gate_timeout' }
        Start-Sleep -Milliseconds 30
    }
}
if (Test-Path -LiteralPath $Module) {
    . $Module
    Initialize-DevelopmentLifetime
    Initialize-DevelopmentLifetime
}
$arguments = '-NoProfile -NonInteractive -File "' + $ChildScript +
    '" -ChildReady "' + $ChildReady + '"'
$child = Start-Process -FilePath (Join-Path $PSHOME 'pwsh.exe') -ArgumentList $arguments `
    -WindowStyle Hidden -PassThru
try {
    $deadline = [datetime]::UtcNow.AddSeconds(12)
    while (-not (Test-Path -LiteralPath $ChildReady)) {
        if ([datetime]::UtcNow -gt $deadline) { throw 'isolated_child_not_ready' }
        Start-Sleep -Milliseconds 30
    }
    $leaf = Get-Content -LiteralPath $ChildReady -Raw | ConvertFrom-Json
    if ($leaf.pid -ne $child.Id) { throw 'isolated_child_receipt_mismatch' }
    [GC]::Collect(); [GC]::WaitForPendingFinalizers()
    @{owner_pid=$PID;child=@{pid=$child.Id;born=$child.StartTime.ToFileTimeUtc().ToString()};
        grand=$leaf.grand;module_present=(Test-Path -LiteralPath $Module)} |
        ConvertTo-Json -Compress | Set-Content -LiteralPath $Ready -Encoding utf8
    $deadline = [datetime]::UtcNow.AddSeconds(45)
    while (-not (Test-Path -LiteralPath $Release) -and [datetime]::UtcNow -lt $deadline) {
        Start-Sleep -Milliseconds 30
    }
} finally {
    [IO.File]::WriteAllText($Ready + '.cleanup', 'normal_cleanup_complete')
}
'''


def spawn_owner(tmp_path, start_gate=None):
    child = tmp_path / "child.ps1"
    owner = tmp_path / "owner.ps1"
    child.write_text(CHILD, encoding="utf-8", newline="\n")
    owner.write_text(OWNER, encoding="utf-8", newline="\n")
    ready = tmp_path / "ready.json"
    release = tmp_path / "release"
    stdout = (tmp_path / "owner.stdout").open("wb")
    stderr = (tmp_path / "owner.stderr").open("wb")
    arguments = [PWSH, "-NoProfile", "-NonInteractive", "-File", str(owner), "-Module", str(MODULE),
                 "-ChildScript", str(child), "-Ready", str(ready), "-ChildReady",
                 str(tmp_path / "child.json"), "-Release", str(release)]
    if start_gate:
        arguments += ["-StartGate", str(start_gate)]
    process = subprocess.Popen(
        arguments,
        stdout=stdout, stderr=stderr, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    stdout.close()
    stderr.close()
    return process, ready, release


def wait_receipt(process, ready):
    deadline = time.monotonic() + 18
    while time.monotonic() < deadline and process.poll() is None:
        if ready.exists():
            try:
                return json.loads(ready.read_text(encoding="utf-8-sig"))
            except json.JSONDecodeError:
                pass
        time.sleep(0.03)
    raise AssertionError((ready.parent / "owner.stderr").read_text(encoding="utf-8-sig"))


def stop_popen(process):
    if process.poll() is None:
        process.terminate()  # Popen retains the original native process handle.
    process.wait(timeout=5)


def test_owner_crash_reaps_child_tree_without_touching_unrelated_process(tmp_path):
    outsider = subprocess.Popen(
        [PWSH, "-NoProfile", "-NonInteractive", "-Command", "Start-Sleep -Seconds 45"],
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    owner, ready, _ = spawn_owner(tmp_path)
    processes = []
    try:
        receipt = wait_receipt(owner, ready)
        assert receipt["owner_pid"] == owner.pid
        processes = [NativeProcess(receipt[kind]) for kind in ("child", "grand")]
        assert all(not process.exited() for process in processes)
        stop_popen(owner)
        assert all(process.exited(3000) for process in processes), (
            "owner died but owned tree survived"
        )
        assert outsider.poll() is None, "unrelated process must not enter the private lifetime job"
    finally:
        stop_popen(owner)
        for process in processes:
            process.cleanup()
        stop_popen(outsider)


def test_normal_exit_finishes_cleanup_before_reaping_child_tree(tmp_path):
    owner, ready, release = spawn_owner(tmp_path)
    processes = []
    try:
        receipt = wait_receipt(owner, ready)
        processes = [NativeProcess(receipt[kind]) for kind in ("child", "grand")]
        release.write_text("exit", encoding="utf-8")
        assert owner.wait(timeout=6) == 0
        assert ready.with_name(ready.name + ".cleanup").read_text() == "normal_cleanup_complete"
        assert all(process.exited(3000) for process in processes)
    finally:
        stop_popen(owner)
        for process in processes:
            process.cleanup()


def test_owner_already_in_outer_job_can_nest_private_lifetime_job(tmp_path):
    outer = NativeOuterJob()
    gate = tmp_path / "outer-assigned"
    owner, ready, _ = spawn_owner(tmp_path, gate)
    processes = []
    try:
        outer.assign(owner)
        gate.write_text("assigned", encoding="utf-8")
        receipt = wait_receipt(owner, ready)
        processes = [NativeProcess(receipt[kind]) for kind in ("child", "grand")]
        stop_popen(owner)
        assert all(process.exited(3000) for process in processes)
    finally:
        stop_popen(owner)
        for process in processes:
            process.cleanup()
        outer.close()


WIRING = r'''
param([string]$Product,[string]$Controls,[string]$ChildMarker,[bool]$Dev)
$ErrorActionPreference = 'Stop'
$tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Product,[ref]$tokens,[ref]$errors)
if ($errors.Count) { throw 'production_script_parse_failed' }
$wiring=@($ast.EndBlock.Statements | Where-Object {
    $_ -is [Management.Automation.Language.IfStatementAst] -and
    $_.Extent.Text.Contains('Initialize-DevelopmentLifetime')
})
if ($wiring.Count -ne 1) { throw 'development_lifetime_wiring_missing_or_duplicated' }
$firstChild=$ast.FindAll({param($node) $node -is [Management.Automation.Language.CommandAst] -and
    $node.GetCommandName() -in @('Start-ProductProcess','Initialize-DevelopmentPlugin')},$true) |
    Sort-Object { $_.Extent.StartOffset } | Select-Object -First 1
if ($wiring[0].Extent.EndOffset -ge $firstChild.Extent.StartOffset) {
    throw 'lifetime_wiring_after_child'
}
$DevelopmentMode=$Dev
try {
    $code=$wiring[0].Extent.Text.Replace('Join-Path $PSScriptRoot','Join-Path $Controls')
    Invoke-Expression $code
    [IO.File]::WriteAllText($ChildMarker,'would_start_child')
    @{next_child_reached=$true} | ConvertTo-Json -Compress
} catch {
    $native=$_.Exception
    while ($native.InnerException) { $native=$native.InnerException }
    @{message=$native.Message;native_error=$native.NativeErrorCode} | ConvertTo-Json -Compress
    exit 23
}
'''


def invoke_wiring(tmp_path, development_mode):
    controls = tmp_path / "infra/dsh"
    controls.mkdir(parents=True)
    # Force a real native invalid-process-handle failure before self-assignment.
    source = MODULE.read_text(encoding="utf-8")
    bad = source.replace("AssignProcessToJobObject(created, GetCurrentProcess())",
                         "AssignProcessToJobObject(created, IntPtr.Zero)")
    assert bad != source
    (controls / MODULE.name).write_text(bad, encoding="utf-8", newline="\n")
    runner = tmp_path / "wiring.ps1"
    runner.write_text(WIRING, encoding="utf-8", newline="\n")
    marker = tmp_path / "business-child"
    result = subprocess.run(
        [PWSH, "-NoProfile", "-NonInteractive", "-File", str(runner), "-Product",
         str(ROOT / "infra/dsh/run-product.ps1"), "-Controls", str(controls),
         "-ChildMarker", str(marker), "-Dev:" + ("$true" if development_mode else "$false")],
        capture_output=True, text=True, encoding="utf-8", timeout=15,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return result, marker


def test_native_assignment_failure_blocks_first_business_child(tmp_path):
    result, marker = invoke_wiring(tmp_path, True)
    assert result.returncode == 23, result.stdout + result.stderr
    receipt = json.loads(result.stdout.strip())
    assert receipt["native_error"] == 6
    assert receipt["message"] == "development_lifetime_assign_failed"
    assert not marker.exists()


def test_release_mode_does_not_load_or_assign_dev_lifetime_job(tmp_path):
    result, marker = invoke_wiring(tmp_path, False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout.strip())["next_child_reached"] is True
    assert marker.read_text() == "would_start_child"
