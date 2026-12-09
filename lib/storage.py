"""Private state, process identity and durable writes on Linux."""

import fcntl
import json
import os
import signal
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

from harness import BIN, ROOT as HARNESS_HOME

ROOT = Path(os.getenv("AUTOPILOT_HOME") or HARNESS_HOME / "autopilot").expanduser().resolve()
CLI = BIN / "autopilot"
DEFAULTS = dict(poll=2, continuation=60, heartbeat=1500, condition_poll=60,
                stuck_turns=3, hourly_turns=12, turn_timeout=7200)
BOOT = Path("/proc/sys/kernel/random/boot_id").read_text().strip()


def read(path, default=None):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return default


def write(path, value):
    with NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as file:
        json.dump(value, file)
        file.flush()
        os.fsync(file.fileno())
    os.replace(file.name, path)
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def init():
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    if ROOT.stat().st_uid != os.getuid() or ROOT.stat().st_mode & 0o077:
        raise ValueError(f"State directory must be private (0700) and owned by you: {ROOT}")
    (ROOT / "logs").mkdir(mode=0o700, exist_ok=True)


def config():
    options = DEFAULTS | read(ROOT / "config.json", {})
    for key, default in DEFAULTS.items():
        value = options[key]
        if type(value) not in (int, float) or not 0 < value < float("inf"):
            raise ValueError(f"Invalid config value for {key}")
        if key in ("stuck_turns", "hourly_turns") and type(value) is not int:
            raise ValueError(f"{key} must be an integer")
    return options


@contextmanager
def lock(name, nonblocking=False):
    with (ROOT / name).open("a") as file:
        mode = fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblocking else 0)
        fcntl.flock(file, mode)
        yield file.fileno()


@contextmanager
def transaction():
    with lock("state.lock"):
        path = ROOT / "state.json"
        state = read(path, {"sessions": {}, "enabled": False})
        before = json.dumps(state)
        yield state
        if json.dumps(state) != before:
            write(path, state)


def identity(pid):
    try:
        proc = Path("/proc") / str(pid)
        if proc.stat().st_uid != os.getuid():
            return None
        fields = (proc / "stat").read_text().rsplit(")", 1)[1].split()
        if fields[0] != "Z":
            return [pid, BOOT, fields[19]]
    except (OSError, IndexError, UnicodeError):
        pass
    return None


def process_start(process):
    age = time.clock_gettime(time.CLOCK_BOOTTIME) - int(process[2]) / os.sysconf("SC_CLK_TCK")
    return time.time() - age


def alive(process):
    return bool(process and process == identity(process[0]))


def terminate(child):
    # Popen checks the child before sending a signal.
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


def log_path(key):
    return ROOT / "logs" / f"{key}.jsonl"


def log(key, event, **data):
    entry = dict(time=stamp(time.time()), event=event, **data)
    with log_path(key).open("a") as file:
        file.write(json.dumps(entry) + "\n")


def stamp(seconds):
    return datetime.fromtimestamp(seconds).astimezone().isoformat(timespec="seconds")


def spawn(*args, nohup=False):
    command = [sys.executable, str(CLI), *args]
    if nohup:
        command.insert(0, "nohup")
    with (ROOT / "logs" / "daemon.stderr").open("ab") as errors:
        return subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=errors,
                                stderr=errors, start_new_session=True)


def stopping(state):
    return not state["enabled"] or (ROOT / "STOP").exists()


def shutdown_signals(callback):
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, callback)
