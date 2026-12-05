"""Windows compatibility shim for Python's Unix-only ``resource`` stdlib module.

Placed strictly at the end of ``PYTHONPATH`` on Windows (``os.name == "nt"``) so
upstream packages such as ``usct-benchlab`` that unconditionally ``import resource``
can discover algorithms and report peak RSS on Windows without patching upstream
snapshots.
"""

from __future__ import annotations

import ctypes
import os
from typing import NamedTuple

error = OSError

RUSAGE_SELF = 0
RUSAGE_CHILDREN = -1
RUSAGE_BOTH = -2
RUSAGE_THREAD = 1

RLIM_INFINITY = -1

RLIMIT_CPU = 0
RLIMIT_FSIZE = 1
RLIMIT_DATA = 2
RLIMIT_STACK = 3
RLIMIT_CORE = 4
RLIMIT_RSS = 5
RLIMIT_NPROC = 6
RLIMIT_NOFILE = 7
RLIMIT_MEMLOCK = 8
RLIMIT_AS = 9
RLIMIT_LOCKS = 10
RLIMIT_SIGPENDING = 11
RLIMIT_MSGQUEUE = 12
RLIMIT_NICE = 13
RLIMIT_RTPRIO = 14
RLIMIT_RTTIME = 15
RLIMIT_OFILE = RLIMIT_NOFILE

_VALID_RUSAGE_WHO = frozenset({RUSAGE_SELF, RUSAGE_CHILDREN, RUSAGE_BOTH, RUSAGE_THREAD})
_LIMITS: dict[int, tuple[int, int]] = {}


class struct_rusage(NamedTuple):
    ru_utime: float = 0.0
    ru_stime: float = 0.0
    ru_maxrss: int = 0
    ru_ixrss: int = 0
    ru_idrss: int = 0
    ru_isrss: int = 0
    ru_minflt: int = 0
    ru_majflt: int = 0
    ru_nswap: int = 0
    ru_inblock: int = 0
    ru_oublock: int = 0
    ru_msgsnd: int = 0
    ru_msgrcv: int = 0
    ru_nsignals: int = 0
    ru_nvcsw: int = 0
    ru_nivcsw: int = 0


if os.name == "nt":
    from ctypes import wintypes

    class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    class _SYSTEM_INFO(ctypes.Structure):
        _fields_ = [
            ("dwOemId", wintypes.DWORD),
            ("dwPageSize", wintypes.DWORD),
            ("lpMinimumApplicationAddress", ctypes.c_void_p),
            ("lpMaximumApplicationAddress", ctypes.c_void_p),
            ("dwActiveProcessorMask", ctypes.c_size_t),
            ("dwNumberOfProcessors", wintypes.DWORD),
            ("dwProcessorType", wintypes.DWORD),
            ("dwAllocationGranularity", wintypes.DWORD),
            ("wProcessorLevel", wintypes.WORD),
            ("wProcessorRevision", wintypes.WORD),
        ]


def _filetime_to_seconds(ft) -> float:
    ticks = (int(ft.dwHighDateTime) << 32) | int(ft.dwLowDateTime)
    return ticks / 10_000_000.0


def _windows_process_metrics() -> tuple[float, float, int]:
    """Return ``(user_s, kernel_s, peak_rss_kib)`` for the current Windows process."""
    if os.name != "nt":
        return 0.0, 0.0, 0

    user_s = 0.0
    kernel_s = 0.0
    peak_kib = 0

    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        get_current_process = kernel32.GetCurrentProcess
        get_current_process.argtypes = []
        get_current_process.restype = wintypes.HANDLE
        handle = get_current_process()

        get_memory_info = getattr(kernel32, "K32GetProcessMemoryInfo", None)
        if get_memory_info is None:
            psapi = ctypes.WinDLL("psapi", use_last_error=True)
            get_memory_info = psapi.GetProcessMemoryInfo
        get_memory_info.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(_PROCESS_MEMORY_COUNTERS),
            wintypes.DWORD,
        ]
        get_memory_info.restype = wintypes.BOOL

        counters = _PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(_PROCESS_MEMORY_COUNTERS)
        if get_memory_info(handle, ctypes.byref(counters), counters.cb):
            # Linux reports ru_maxrss in KiB; usctbench divides by 1024 on non-darwin platforms.
            peak_kib = int(counters.PeakWorkingSetSize) // 1024
    except Exception:
        peak_kib = 0

    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        get_current_process = kernel32.GetCurrentProcess
        get_current_process.argtypes = []
        get_current_process.restype = wintypes.HANDLE
        handle = get_current_process()

        get_process_times = kernel32.GetProcessTimes
        get_process_times.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
        ]
        get_process_times.restype = wintypes.BOOL

        creation = wintypes.FILETIME()
        exit_time = wintypes.FILETIME()
        kernel_time = wintypes.FILETIME()
        user_time = wintypes.FILETIME()
        if get_process_times(
            handle,
            ctypes.byref(creation),
            ctypes.byref(exit_time),
            ctypes.byref(kernel_time),
            ctypes.byref(user_time),
        ):
            user_s = _filetime_to_seconds(user_time)
            kernel_s = _filetime_to_seconds(kernel_time)
    except Exception:
        user_s = 0.0
        kernel_s = 0.0

    return user_s, kernel_s, peak_kib


def getrusage(who: int = RUSAGE_SELF) -> struct_rusage:
    if who not in _VALID_RUSAGE_WHO:
        raise ValueError("invalid who parameter")
    if who == RUSAGE_CHILDREN:
        return struct_rusage()
    user_s, kernel_s, peak_kib = _windows_process_metrics()
    return struct_rusage(ru_utime=user_s, ru_stime=kernel_s, ru_maxrss=peak_kib)


def getrlimit(resource: int) -> tuple[int, int]:
    if not isinstance(resource, int):
        raise TypeError("an integer is required")
    return _LIMITS.get(int(resource), (RLIM_INFINITY, RLIM_INFINITY))


def setrlimit(resource: int, limits: tuple[int, int]) -> None:
    if not isinstance(resource, int):
        raise TypeError("an integer is required")
    try:
        soft, hard = limits
    except (TypeError, ValueError) as exc:
        raise ValueError("expected a tuple of 2 integers") from exc
    if not isinstance(soft, int) or not isinstance(hard, int):
        raise TypeError("limit values must be integers")
    if soft != RLIM_INFINITY and hard != RLIM_INFINITY and soft > hard:
        raise ValueError("current limit exceeds maximum limit")
    if soft == RLIM_INFINITY and hard != RLIM_INFINITY:
        raise ValueError("current limit exceeds maximum limit")
    _LIMITS[int(resource)] = (int(soft), int(hard))


def getpagesize() -> int:
    if os.name == "nt":
        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            get_system_info = kernel32.GetSystemInfo
            get_system_info.argtypes = [ctypes.POINTER(_SYSTEM_INFO)]
            get_system_info.restype = None
            info = _SYSTEM_INFO()
            get_system_info(ctypes.byref(info))
            if info.dwPageSize > 0:
                return int(info.dwPageSize)
        except Exception:
            pass
    return 4096


__all__ = [
    "error",
    "RUSAGE_SELF",
    "RUSAGE_CHILDREN",
    "RUSAGE_BOTH",
    "RUSAGE_THREAD",
    "RLIM_INFINITY",
    "RLIMIT_CPU",
    "RLIMIT_FSIZE",
    "RLIMIT_DATA",
    "RLIMIT_STACK",
    "RLIMIT_CORE",
    "RLIMIT_RSS",
    "RLIMIT_NPROC",
    "RLIMIT_NOFILE",
    "RLIMIT_MEMLOCK",
    "RLIMIT_AS",
    "RLIMIT_LOCKS",
    "RLIMIT_SIGPENDING",
    "RLIMIT_MSGQUEUE",
    "RLIMIT_NICE",
    "RLIMIT_RTPRIO",
    "RLIMIT_RTTIME",
    "RLIMIT_OFILE",
    "struct_rusage",
    "getrusage",
    "getrlimit",
    "setrlimit",
    "getpagesize",
]
