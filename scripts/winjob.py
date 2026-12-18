"""Tie the lifetime of a reviewer's entire Windows process tree to a handle."""
from contextlib import contextmanager
import ctypes as ct
from ctypes import wintypes as wt
import subprocess
from time import monotonic


def communicate_until(child, payload, timeout, stop):
    """Poll for cancellation inside contain(), sending stdin exactly once."""
    if stop is None:
        return child.communicate(payload, timeout)
    deadline = monotonic() + timeout
    while not stop.is_set():
        left = deadline - monotonic()
        if left <= 0:
            break
        try:
            return child.communicate(payload, min(left, 0.5))
        except subprocess.TimeoutExpired:
            payload = None
    raise TimeoutError


class BasicLimits(ct.Structure):
    _fields_ = [
        ("process_time", ct.c_int64), ("job_time", ct.c_int64), ("flags", wt.DWORD),
        ("minimum_working_set", ct.c_size_t), ("maximum_working_set", ct.c_size_t),
        ("active_process_limit", wt.DWORD), ("affinity", ct.c_size_t),
        ("priority", wt.DWORD), ("scheduling", wt.DWORD),
    ]


class ExtendedLimits(ct.Structure):
    _fields_ = [("basic", BasicLimits), ("io_counters", ct.c_uint64 * 6),
                ("memory_limits_and_peaks", ct.c_size_t * 4)]


kernel = ct.WinDLL("kernel32", use_last_error=True)
create = kernel.CreateJobObjectW
create.argtypes = (wt.LPVOID, wt.LPCWSTR)
create.restype = wt.HANDLE
set_info = kernel.SetInformationJobObject
set_info.argtypes = (wt.HANDLE, ct.c_int, wt.LPVOID, wt.DWORD)
assign = kernel.AssignProcessToJobObject
assign.argtypes = (wt.HANDLE, wt.HANDLE)
close = kernel.CloseHandle
close.argtypes = (wt.HANDLE,)


@contextmanager
def job_limits(max_processes=None):
    job = create(None, None)
    if not job:
        raise ct.WinError(ct.get_last_error())
    try:
        limits = ExtendedLimits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if max_processes is not None:
            if type(max_processes) is not int or not 1 <= max_processes <= 0xffffffff:
                raise ValueError("invalid process limit")
            limits.basic.flags |= 0x8  # JOB_OBJECT_LIMIT_ACTIVE_PROCESS
            limits.basic.active_process_limit = max_processes
        if not set_info(job, 9, ct.byref(limits), ct.sizeof(limits)):
            raise ct.WinError(ct.get_last_error())
        yield job
    finally:
        close(job)


@contextmanager
def contain(process, *, max_processes=None):
    """Child waits for stdin before launching any CLI. Fail closed on assignment errors."""
    with job_limits(max_processes) as job:
        if not assign(job, int(process._handle)):
            raise ct.WinError(ct.get_last_error())
        yield
