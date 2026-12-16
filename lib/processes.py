"""Process identity on Linux and macOS.

An identity is a JSON-friendly [pid, boot, start] list that a reused PID cannot match.
"""

import ctypes
import os
import sys
import time
from pathlib import Path


class LinuxProcesses:
    def __init__(self):
        self.boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()

    def identity(self, pid):
        try:
            proc = Path("/proc") / str(pid)
            if proc.stat().st_uid != os.getuid():
                return None
            fields = (proc / "stat").read_text().rsplit(")", 1)[1].split()
            if fields[0] != "Z":
                return [pid, self.boot, fields[19]]
        except (OSError, IndexError, UnicodeError):
            pass
        return None

    def started(self, process):
        age = time.clock_gettime(time.CLOCK_BOOTTIME) - int(process[2]) / os.sysconf("SC_CLK_TCK")
        return time.time() - age


class BsdInfo(ctypes.Structure):
    """struct proc_bsdinfo from <sys/proc_info.h>."""
    _fields_ = [
        *((name, ctypes.c_uint32) for name in ("flags", "status", "xstatus", "pid", "ppid", "uid", "gid",
                                               "ruid", "rgid", "svuid", "svgid", "reserved")),
        ("comm", ctypes.c_char * 16), ("name", ctypes.c_char * 32),
        *((name, ctypes.c_uint32) for name in ("nfiles", "pgid", "pjobc", "tdev", "tpgid", "nice")),
        ("start_sec", ctypes.c_uint64), ("start_usec", ctypes.c_uint64)]


class MacProcesses:
    PROC_PIDTBSDINFO = 3
    SZOMB = 5

    def __init__(self):
        self.pidinfo = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidinfo
        self.pidinfo.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int]

    def identity(self, pid):
        info, size = BsdInfo(), ctypes.sizeof(BsdInfo)
        if self.pidinfo(pid, self.PROC_PIDTBSDINFO, 0, ctypes.byref(info), size) != size:
            return None
        if info.uid != os.getuid() or info.status == self.SZOMB:
            return None
        # The start time is absolute, so no boot ID is needed.
        return [pid, "macos", f"{info.start_sec}.{info.start_usec:06d}"]

    def started(self, process):
        return float(process[2])


PLATFORM = MacProcesses() if sys.platform == "darwin" else LinuxProcesses()
identity = PLATFORM.identity
process_start = PLATFORM.started


def alive(process):
    return bool(process and process == identity(process[0]))
