"""Detached jobs and polled wait conditions."""

import os
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

from processes import alive, identity
from storage import ROOT, log_path, read, spawn, stamp, write


def file_mark(path):
    try:
        stat = Path(path).stat()
        return [stat.st_ino, stat.st_mtime_ns, stat.st_size]
    except FileNotFoundError:
        return None


def result_path(key):
    return ROOT / "logs" / f"{key}.result"


def execute(key, command, timeout=None):
    started = time.time()
    with log_path(key).open("ab") as output:
        try:
            code = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=output,
                                  stderr=subprocess.STDOUT, timeout=timeout).returncode
        except subprocess.TimeoutExpired:
            code = 124
        except OSError as error:
            output.write(f"{error}\n".encode())
            code = 127
    write(result_path(key), {"code": code, "end": time.time(), "start": started})


def tail(path):
    try:
        with Path(path).open("rb") as file:
            file.seek(max(0, file.seek(0, os.SEEK_END) - 65536))
            return "\n".join(file.read().decode(errors="replace").splitlines()[-20:])
    except OSError:
        return ""


def enqueue(session, kind, message, now):
    session["events"].append(dict(id=uuid4().hex, kind=kind, text=message, time=now))


def check_activities(session, now, options):
    for key, job in list(session["jobs"].items()):
        result = read(result_path(key))
        if not result and alive(job["process"]):
            continue
        result = result or dict(code="unknown (PID exited)", end=now, start=job["start"])
        path = job["output"]
        enqueue(session, "job", f"Job {job['name']} finished with exit code {result['code']} "
                f"after {result['end'] - result['start']:.1f}s. Output: {path or 'unavailable'}"
                + (f"\nLast 20 lines:\n{tail(path)}" if path else ""), now)
        del session["jobs"][key]
    for key, wait in list(session["waits"].items()):
        detail = wait["value"]
        if "deadline" in wait and now >= wait["deadline"]:
            message = f"Wait timed out: {detail}"
        elif wait["kind"] == "at" and now >= detail:
            message = f"Scheduled wait reached {stamp(detail)}"
        elif wait["kind"] == "file" and (mark := file_mark(detail)) and mark != wait["mark"]:
            message = f"File exists or changed: {detail}"
        elif wait["kind"] == "until" and check_shell(wait, now, options["condition_poll"]):
            message = f"Shell condition is true: {detail}"
        else:
            continue
        enqueue(session, "condition", message, now)
        del session["waits"][key]


def check_shell(wait, now, interval):
    if check := wait.get("check"):
        result = read(result_path(check))
        if result and result["code"] == 0:
            return True
        if not result and alive(wait["process"]):
            return False
    if now >= wait.get("next", 0):
        wait["check"] = uuid4().hex
        wait["next"] = now + interval
        child = spawn("_condition", wait["check"], wait["cwd"], wait["value"], str(min(interval, 30)))
        wait["process"] = identity(child.pid)
    return False


def when_at(value, now):
    if len(value) == 5 and value[2] == ":":
        current = datetime.fromtimestamp(now)
        hour, minute = map(int, value.split(":"))
        target = current.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if target <= current:
            target += timedelta(days=1)
        return target.timestamp()
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
