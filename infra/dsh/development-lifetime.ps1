# This module is loaded only by the dedicated DEV supervisor process.
if (-not ('DevelopmentSupervisorLifetime' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;

public static class DevelopmentSupervisorLifetime
{
    // Never dispose or replace this handle after self-assignment: the owner is
    // also a member. Process exit closes it after normal supervisor cleanup.
    private static SafeFileHandle ownerJob;
    private static readonly object Gate = new object();

    [StructLayout(LayoutKind.Sequential)]
    private struct BasicLimits
    {
        public long ProcessTime, JobTime;
        public uint Flags;
        public UIntPtr MinWorkingSet, MaxWorkingSet;
        public uint ActiveProcesses;
        public UIntPtr Affinity;
        public uint PriorityClass, SchedulingClass;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct IoCounters
    {
        public ulong ReadOperations, WriteOperations, OtherOperations;
        public ulong ReadBytes, WriteBytes, OtherBytes;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct ExtendedLimits
    {
        public BasicLimits Basic;
        public IoCounters Io;
        public UIntPtr ProcessMemory, JobMemory, PeakProcessMemory, PeakJobMemory;
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern SafeFileHandle CreateJobObjectW(IntPtr attributes, string name);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool SetInformationJobObject(
        SafeFileHandle job, int kind, ref ExtendedLimits limits, uint size);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool AssignProcessToJobObject(SafeFileHandle job, IntPtr process);

    [DllImport("kernel32.dll")]
    private static extern IntPtr GetCurrentProcess();

    public static void Initialize()
    {
        lock (Gate)
        {
            if (ownerJob != null) return;
            // NULL attributes means non-inheritable; NULL name means private.
            var created = CreateJobObjectW(IntPtr.Zero, null);
            if (created.IsInvalid)
                throw new Win32Exception(Marshal.GetLastWin32Error(), "development_lifetime_create_failed");
            var limits = new ExtendedLimits();
            limits.Basic.Flags = 0x2000; // JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE only.
            if (!SetInformationJobObject(created, 9, ref limits,
                (uint)Marshal.SizeOf(typeof(ExtendedLimits))))
            {
                int error = Marshal.GetLastWin32Error();
                created.Dispose();
                throw new Win32Exception(error, "development_lifetime_configure_failed");
            }
            // Existing Task/Scheduler jobs can nest on supported Windows. Do
            // not request breakaway or fall back to starting unowned children.
            if (!AssignProcessToJobObject(created, GetCurrentProcess()))
            {
                int error = Marshal.GetLastWin32Error();
                created.Dispose();
                throw new Win32Exception(error, "development_lifetime_assign_failed");
            }
            ownerJob = created;
        }
    }
}
'@
}

function Initialize-DevelopmentLifetime {
    [DevelopmentSupervisorLifetime]::Initialize()
}
