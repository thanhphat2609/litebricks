"""CPUs and memory of this machine, as Docker sees them or from the operating system. Stdlib only."""

from __future__ import annotations

import ctypes
import platform
import subprocess

MIB = 1024**2
GIB = 1024**3


def docker_resources() -> tuple[int, int, str] | None:
    try:
        out = subprocess.run(
            ["docker", "info", "--format", "{{.MemTotal}} {{.NCPU}}"],
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        ).stdout.split()
        return int(out[0]), int(out[1]), "docker info"
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def os_memory() -> int:
    system = platform.system()
    if system == "Linux":
        with open("/proc/meminfo", encoding="utf-8") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) * 1024
    if system == "Darwin":
        return int(
            subprocess.run(
                ["sysctl", "-n", "hw.memsize"],
                capture_output=True,
                text=True,
                check=True,
            ).stdout
        )
    if system == "Windows":

        class MemStatus(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        st = MemStatus()
        st.dwLength = ctypes.sizeof(MemStatus)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))
        return int(st.ullTotalPhys)
    raise RuntimeError(f"cannot detect memory on {system}; pass --mem-gb")
