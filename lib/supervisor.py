"""Restart guard, wake scheduling and independent turn workers."""

import hashlib
import os
import subprocess
import time
from pathlib import Path
from uuid import uuid4

from harness import BIN
from activities import check_activities, result_path, tail
from processes import alive, identity
from rollouts import Rollout, command
from storage import (ROOT, config, lock, log, read, shutdown_signals,
                     spawn, stamp, stopping, terminate, transaction, write)

STUCK_DELAYS = (60, 300, 1800, 7200)
STOPPED = {"paused", "stopped", "detached"}
RULES = """Continue autonomously.
Do not end the turn to report progress.
Before ending, set autopilot status.
Register background jobs or waits with autopilot instead of sleeping.
Confirm first for sudo, pushes without prior permission, new external services, deletions, scheduled jobs and other people's processes. If you need the human, put the question in your work file, mark blocked and continue independent work.
Keep the work file current."""


def fingerprint(root):
    digest = hashlib.sha256()
    for directory, dirs, files in os.walk(root):
        dirs[:] = sorted(name for name in dirs if name not in (".git", "__pycache__")
                         and Path(directory, name) != ROOT)
        for name in sorted(files):
            if name == ".git":
                continue
            path = Path(directory, name)
            try:
                stat = path.lstat()
            except FileNotFoundError:
                continue
            digest.update(os.fsencode(path.relative_to(root)))
            digest.update(f"\0{stat.st_mtime_ns}\n".encode())
    return digest.hexdigest()


def new_session(key, name, path, cwd, workfile, rollout, now):
    return dict(id=key, name=name, path=str(path), cwd=str(cwd), workfile=str(workfile),
                attached=now, mode="attached", status="working", reason="", events=[],
                jobs={}, waits={}, job_serial=0, last_job_serial=0, observed=rollout.end,
                fingerprint=fingerprint(cwd), stuck=0, stuck_until=0, missing=0,
                failures=0, retry=0)


def observe(session, rollout, options):
    if rollout.end is None or list(rollout.end) == session["observed"]:
        return
    turn, ended = rollout.end
    signal = session.get("status_signal", {})
    status, reason = "working", ""
    if signal.get("turn") == turn:
        status, reason = signal["status"], signal["reason"]
    else:
        session["missing"] += 1
    files = fingerprint(session["cwd"])
    progress = (files != session["fingerprint"] or reason != session["reason"]
                or session["job_serial"] != session["last_job_serial"])
    stuck = 0 if progress or status != "working" else session["stuck"] + 1
    delay = max(0, stuck - options["stuck_turns"] + 1)
    session.update(observed=list(rollout.end), status=status, reason=reason, fingerprint=files,
                   last_job_serial=session["job_serial"], stuck=stuck,
                   stuck_until=ended + STUCK_DELAYS[min(delay - 1, len(STUCK_DELAYS) - 1)]
                   if delay else 0)


def settle(session, rollout, now):
    flight = session.get("flight")
    if flight is None:
        return
    result = read(result_path(flight["id"]))
    if result is None:
        if now < flight["lease"] or alive(flight.get("process")) or alive(flight.get("child")):
            return
        try:
            with lock(f"{session['id']}.turn.lock", nonblocking=True):
                pass
        except BlockingIOError:
            return
        result = {"code": 1, "error": "turn worker disappeared"}
        log(session["id"], "exit", wake=flight["id"], duration=now - flight["start"], **result)
    if result["code"] == "deferred":
        del session["flight"]
        return
    if result["code"] == 0 or flight["id"] in rollout.receipts:
        consumed = set(flight["events"])
        session["events"] = [event for event in session["events"] if event["id"] not in consumed]
        if result["code"] != 0:
            session["abandoned"] = rollout.receipts[flight["id"]]
    if result["code"] == 0:
        session.update(failures=0, retry=0, error="", last_wake=now)
    else:
        failures = session["failures"] + 1
        delay = min(1800, 60 * 2 ** min(failures - 1, 5))
        session.update(failures=failures, retry=now + delay,
                       error=result.get("error") or f"Codex exited {result['code']}")
    del session["flight"]


def plan(session, rollout, state, now, options):
    if stopping(state):
        return None, "supervisor stopped", []
    if session["mode"] in STOPPED:
        return None, session["mode"], []
    if session.get("flight") or (rollout.active and rollout.active != session.get("abandoned")):
        return None, "turn running", []
    status = session["status"]
    eligible = [event for event in session["events"]
                if status not in ("blocked", "done") or event["kind"] == "message"]
    activity = max(session["attached"], session.get("last_wake", 0), rollout.end[1] if rollout.end else 0)
    if eligible:
        at, why = now, ", ".join(dict.fromkeys(event["kind"] for event in eligible))
    elif status == "working":
        at, why = activity + options["continuation"], "work remains"
    elif status == "waiting" and (session["jobs"] or session["waits"]):
        at, why = activity + options["heartbeat"], "heartbeat"
        scheduled = [wait["value"] for wait in session["waits"].values() if wait["kind"] == "at"]
        scheduled += [wait["deadline"] for wait in session["waits"].values() if "deadline" in wait]
        if scheduled and min(scheduled) < at:
            at, why = min(scheduled), "scheduled condition or timeout"
    else:
        return None, "message" if status in ("blocked", "done") else "job, condition or message", []
    recent = [start for start in rollout.started if start > now - 3600]
    hourly = recent[-options["hourly_turns"]] + 3600 if len(recent) >= options["hourly_turns"] else 0
    for delay, label in ((session["stuck_until"], "stuck"), (session["retry"], session.get("error", "retry")),
                         (rollout.rate_until(now), "rate limit"), (hourly, "hourly turn cap")):
        if delay > at:
            at, why = delay, label
    return at, why, eligible


def prompt(session, key, why, events):
    folder = str(Path.home())
    workfile = session["workfile"]
    if workfile.startswith(folder + "/"):
        workfile = "~" + workfile[len(folder):]
    detail = "\n\n".join(f"{event['kind'].capitalize()}: {event['text']}" for event in events)
    if not detail:
        detail = ("Check registered jobs and conditions." if why == "heartbeat" else
                  "Continue: re-read HANDOFF/your work file, then do the next step.")
    return f"Autopilot wake {key} — supervisor: {why}\nWork file: {workfile}\n{RULES}\n\n{detail}"


def tick(cache, options):
    launches = []
    with transaction() as state:
        if stopping(state):
            return False
        now = time.time()
        for key, session in state["sessions"].items():
            if session["mode"] == "detached" and not session.get("flight"):
                continue
            try:
                rollout = cache.setdefault(key, Rollout()).scan(session["path"])
                observe(session, rollout, options)
                settle(session, rollout, now)
                if session["mode"] == "attached":
                    check_activities(session, now, options)
                at, why, events = plan(session, rollout, state, now, options)
                session["next"] = [at, why]
                if at is not None and at <= now and why != "scheduled condition or timeout":
                    identifier = uuid4().hex
                    session["flight"] = dict(id=identifier, events=[event["id"] for event in events],
                                             why=why, start=now, lease=now + 10, latest=rollout.latest,
                                             prompt=prompt(session, identifier, why, events))
                    launches.append((key, identifier))
            except (OSError, ValueError, KeyError) as error:
                session["next"] = [None, str(error)]
    for key, identifier in launches:
        spawn("_turn", key, identifier)
    return True


def environment():
    env = os.environ.copy()
    for name in ("CODEX_THREAD_ID", "CODEX_SESSION_ID", "CODEX_INTERNAL_ORIGINATOR_OVERRIDE",
                 "CODEX_TOOL_CALL_ID", "AUTOPILOT_SESSION"):
        env.pop(name, None)
    env["PATH"] = os.pathsep.join((str(BIN), env.get("PATH", "")))
    return env


def turn(key, identifier):
    result = {"code": "deferred"}
    started = time.time()
    with lock(f"{key}.turn.lock"):
        with transaction() as state:
            session = state["sessions"][key]
            flight = session.get("flight", {})
            if flight.get("id") != identifier:
                return
            flight["process"] = identity(os.getpid())
            path, cwd = session["path"], session["cwd"]
        try:
            rollout = Rollout().scan(path)
            child = None
            with transaction() as state:
                session = state["sessions"][key]
                ready = not stopping(state) and session["mode"] == "attached"
                if ready and rollout.latest == flight["latest"] and (
                        not rollout.active or rollout.active == session.get("abandoned")):
                    arguments = command(session, rollout.settings)
                    log(key, "wake", wake=identifier, reason=flight["why"], command=arguments)
                    output = ROOT / "logs" / f"{identifier}.codex.log"
                    directory = rollout.settings.get("cwd", cwd)
                    with output.open("ab") as stream:
                        child = subprocess.Popen(arguments, cwd=directory, env=environment(),
                                                 stdin=subprocess.PIPE, stdout=stream, stderr=stream)
                    flight["child"] = identity(child.pid)
            if child is not None:
                try:
                    child.communicate(flight["prompt"].encode(), timeout=config()["turn_timeout"])
                    result = {"code": child.returncode, "output": str(output)}
                    if child.returncode:
                        details = tail(output).lower()
                        if "active writer" in details or "writer lock" in details:
                            result["error"] = "thread is open in another Codex client"
                except subprocess.TimeoutExpired:
                    terminate(child)
                    result = {"code": 124, "error": "Codex turn timed out", "output": str(output)}
        except (OSError, ValueError, KeyError) as error:
            result = {"code": 1, "error": str(error)}
        log(key, "exit", wake=identifier, duration=time.time() - started, **result)
        write(result_path(identifier), result)


def daemon():
    with lock("daemon.lock", nonblocking=True):
        log("daemon", "start", pid=os.getpid())
        cache = {}
        try:
            while tick(cache, options := config()):
                time.sleep(options["poll"])
        finally:
            log("daemon", "exit", pid=os.getpid())


def guard():
    with lock("guard.lock", nonblocking=True):
        shutdown_signals(stop_guard)
        log("daemon", "guard_start", pid=os.getpid())
        delay = 1
        try:
            while True:
                with transaction() as state:
                    if stopping(state):
                        return
                started = time.monotonic()
                child = spawn("_daemon")
                code = child.wait()
                log("daemon", "daemon_exit", code=code, duration=time.monotonic() - started)
                with transaction() as state:
                    if stopping(state):
                        return
                time.sleep(delay)
                delay = min(60, delay * 2) if time.monotonic() - started < 10 else 1
        finally:
            log("daemon", "guard_exit", pid=os.getpid())


def stop_guard(*_):
    raise SystemExit(0)
