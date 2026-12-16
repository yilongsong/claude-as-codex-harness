#!/usr/bin/env python3
"""Acceptance tests. This file also serves as the fake Codex executable."""

import json
import os
import signal
import subprocess
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

CLI = Path(__file__).resolve().parents[1] / "bin" / "autopilot"
SESSION = "00000000-0000-4000-8000-000000000001"
SETTINGS = dict(model="test-model", effort="high", approval_policy="never",
                sandbox_policy={"type": "danger-full-access"})


def rows(path):
    try:
        return [json.loads(line) for line in path.read_text().splitlines()]
    except FileNotFoundError:
        return []


def emit(path, kind, row=None, **payload):
    from datetime import datetime, timezone
    with path.open("a") as file:
        file.write(json.dumps(dict(timestamp=datetime.now(timezone.utc).isoformat(),
                                   type=row or "event_msg", payload=dict(type=kind, **payload))) + "\n")


def fake():
    area = Path(os.environ["AUTOPILOT_HOME"])
    rollout = Path(os.environ["TEST_ROLLOUT"])
    values = (area / "behavior").read_text().split()
    prompt = sys.stdin.read()
    assert sys.argv[-3:] == ["resume", SESSION, "-"]
    effort = "ultra" if "override" in values else SETTINGS["effort"]
    for setting in ('approval_policy="never"', f'model_reasoning_effort="{effort}"', "danger-full-access"):
        assert setting in sys.argv
    with (area / "received").open("a") as file:
        file.write(json.dumps(prompt) + "\n")
    if "fail" in values:
        raise SystemExit(1)
    active = uuid4().hex
    emit(rollout, "task_started", turn_id=active)
    emit(rollout, "message", row="response_item", role="user",
         content=[{"type": "input_text", "text": prompt}])
    if "hang" in values:
        time.sleep(10)
    while (area / "hold").exists():
        time.sleep(.025)
    if "missing" not in values:
        env = os.environ | {"CODEX_THREAD_ID": SESSION}
        subprocess.run([CLI, "status", "waiting", "idle in the fake"], env=env, check=True)
    emit(rollout, "task_complete", turn_id=active, last_agent_message="Fake done")


class Acceptance(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.area = Path(self.temp.name).resolve()
        self.work = self.area / "work"
        self.work.mkdir()
        sessions = self.area / "codex" / "sessions" / "2026" / "12" / "08"
        sessions.mkdir(parents=True)
        self.rollout = sessions / f"rollout-2026-12-08T00-00-00-{SESSION}.jsonl"
        self.root = self.area / "state"
        self.root.mkdir(mode=0o700)
        self.env = os.environ.copy()
        for key in ("CODEX_THREAD_ID", "CODEX_SESSION_ID", "AUTOPILOT_SESSION"):
            self.env.pop(key, None)
        self.env.update(CODEX_HOME=str(self.area / "codex"), AUTOPILOT_HOME=str(self.root),
                        TEST_ROLLOUT=str(self.rollout), AUTOPILOT_CODEX=str(Path(__file__).resolve()))
        self.options = dict(poll=.035, continuation=.1, heartbeat=10, condition_poll=.2)
        self.configure()
        self.behavior = self.root / "behavior"
        self.behavior.write_text("")
        emit(self.rollout, "meta", row="session_meta", id=SESSION, cwd=str(self.work))
        emit(self.rollout, "task_started", turn_id="human")
        emit(self.rollout, "settings", row="turn_context", cwd=str(self.work), **SETTINGS)
        self.cli("attach", "--cwd", self.work, "--name", "target")
        self.addCleanup(self.shutdown)

    def configure(self, **options):
        self.options.update(options)
        (self.root / "config.json").write_text(json.dumps(self.options))

    def cli(self, *args, agent=False):
        env = self.env | ({"CODEX_THREAD_ID": SESSION} if agent else {})
        return subprocess.run([CLI, *args], env=env, cwd=self.work, check=True,
                              capture_output=True, text=True).stdout

    def eventually(self, predicate, seconds=5):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if result := predicate():
                return result
            time.sleep(.025)
        self.fail(f"Timed out\n{self.cli('list')}\n{self.received()}")

    def shutdown(self):
        self.cli("stop", "--all")
        log = self.root / "logs" / "daemon.jsonl"
        self.eventually(lambda: any(row["event"] == "guard_exit" for row in rows(log)))
        self.eventually(lambda: not self.session().get("flight")
                        or list((self.root / "logs").glob(self.session()["flight"]["id"] + ".result")),
                        seconds=12)

    def session(self):
        return json.loads((self.root / "state.json").read_text())["sessions"][SESSION]

    def received(self):
        return rows(self.root / "received")

    def end_human(self, status=None):
        if status:
            self.cli("status", status, "human turn ended", agent=True)
        emit(self.rollout, "task_complete", turn_id="human")

    def delivery(self, text, count=1):
        self.eventually(lambda: any(text in prompt for prompt in self.received()))
        self.eventually(lambda: not self.session().get("flight") and not self.session()["events"])
        self.assertEqual(sum(text in prompt for prompt in self.received()), count)

    def test_model_overrides_set_and_clear(self):
        cache = Path(self.env["CODEX_HOME"]) / "models_cache.json"
        cache.write_text(json.dumps({"models": [
            {"slug": "test-model", "supported_reasoning_levels": [{"effort": "high"}]},
            {"slug": "test-deep", "supported_reasoning_levels": [{"effort": "high"}, {"effort": "ultra"}]},
        ]}))
        self.assertIn("model test-model | effort high", self.cli("list"))
        self.cli("set", "target", "--model", "test-deep")
        self.assertIn("model test-deep | effort high", self.cli("list"))
        with self.assertRaises(subprocess.CalledProcessError) as error:
            self.cli("set", "target", "--effort", "low")
        self.assertIn("Valid efforts: high, ultra", error.exception.stderr)
        self.cli("set", "target", "--effort", "ultra")
        self.assertIn("model test-deep | effort ultra", self.cli("list"))
        self.behavior.write_text("override")
        self.end_human("waiting")
        self.cli("send", "target", "Use overrides")
        self.delivery("Use overrides")

        self.cli("set", "target", "--clear")
        self.assertNotIn("model_overrides", self.session())
        self.assertIn("model test-model | effort high", self.cli("list"))
        self.behavior.write_text("")
        self.cli("send", "target", "Use recorded settings")
        self.delivery("Use recorded settings")
        commands = [row["command"] for row in rows(self.root / "logs" / f"{SESSION}.jsonl")
                    if row["event"] == "wake"]
        self.assertEqual(len(commands), 2)
        for command, model, effort in zip(commands, ("test-deep", "test-model"), ("ultra", "high")):
            self.assertEqual(command[command.index("--model") + 1], model)
            self.assertIn(f'model_reasoning_effort="{effort}"', command)
            self.assertEqual(command[-3:], ["resume", SESSION, "-"])

    def test_overlaps_pause_stop_and_send(self):
        self.cli("send", "target", "wait until human ends")
        time.sleep(.2)
        self.assertEqual(self.received(), [])
        self.cli("pause", "target")
        self.end_human("waiting")
        time.sleep(.2)
        self.assertEqual(self.received(), [])
        self.cli("resume", "target")
        self.delivery("wait until human ends")
        self.cli("stop", "target")
        self.cli("send", "target", "no turn while stopped")
        time.sleep(.2)
        self.assertEqual(len(self.received()), 1)
        self.cli("resume", "target")
        self.delivery("no turn while stopped")

    def test_no_status_and_stuck_reset(self):
        self.behavior.write_text("missing")
        self.end_human()
        self.eventually(lambda: self.session()["stuck"] >= 3)
        before = len(self.received())
        self.assertIn("/stuck", self.cli("list"))
        self.assertEqual(self.session()["missing"], 3)
        time.sleep(.2)
        self.assertEqual(len(self.received()), before)
        self.behavior.write_text("")
        self.cli("send", "target", "human reset")
        self.delivery("human reset")
        self.assertEqual(self.session()["stuck"], 0)

    def test_all_job_and_condition_payloads(self):
        output = self.work / "external.log"
        output.write_text("external output")
        proc = subprocess.Popen(["sleep", ".5"])
        self.addCleanup(proc.wait)
        self.cli("job", "add", "--name", "external", "--pid", str(proc.pid),
                 "--output", output, agent=True)
        self.cli("run", "--name", "managed", "--", "sh", "-c", "echo result; exit 7", agent=True)
        from datetime import datetime
        self.cli("wait", "--at", datetime.now().isoformat(), agent=True)
        self.cli("wait", "--file", "changed", agent=True)
        (self.work / "already").write_text("old")
        self.cli("wait", "--file", "already", agent=True)
        self.cli("wait", "--until", "test -f already", agent=True)
        self.cli("wait", "--file", "never", "--timeout", "0.1s", agent=True)
        (self.work / "changed").touch()
        (self.work / "already").write_text("updated")
        self.end_human("waiting")
        self.eventually(lambda: any("external output" in p for p in self.received()))
        self.eventually(lambda: not self.session()["events"] and not self.session().get("flight"))
        prompts = "\n".join(self.received())
        for detail in ("Job managed finished with exit code 7", "result", "Scheduled wait reached",
                       "File exists or changed: " + str(self.work / "changed"),
                       "File exists or changed: " + str(self.work / "already"),
                       "Wait timed out", "Shell condition is true", "external output"):
            self.assertEqual(prompts.count(detail), 1, detail)

    def test_heartbeat_and_blocked(self):
        self.configure(heartbeat=.4)
        self.cli("wait", "--file", "never", agent=True)
        self.end_human("waiting")
        self.eventually(lambda: len(self.received()) == 1)
        self.cli("pause", "target")
        self.assertIn("supervisor: heartbeat", self.received()[0])
        self.eventually(lambda: not self.session().get("flight"))
        emit(self.rollout, "task_started", turn_id="human")
        self.end_human("blocked")
        (self.work / "never").touch()
        self.cli("resume", "target")
        time.sleep(.2)
        self.assertEqual(len(self.received()), 1)
        self.cli("send", "target", "human answer")
        self.delivery("human answer")

    def test_stop_file_and_hourly_cap(self):
        self.end_human("waiting")
        sentinel = self.root / "STOP"
        sentinel.touch()
        self.cli("send", "target", "after reboot-style start")
        time.sleep(.15)
        self.assertEqual(self.received(), [])
        self.configure(hourly_turns=1)
        sentinel.unlink()
        self.cli("start")
        self.eventually(lambda: "hourly turn cap" in self.cli("list"))
        self.assertEqual(self.received(), [])
        self.configure(hourly_turns=12)
        self.delivery("after reboot-style start")

    def test_rate_and_failure_backoff(self):
        emit(self.rollout, "token_count", rate_limits={"primary": {"used_percent": 96,
                                                                    "resets_at": time.time() + .8}})
        self.behavior.write_text("fail")
        self.end_human("working")
        self.eventually(lambda: "rate limit" in self.cli("list"))
        self.assertEqual(len(self.received()), 0)
        self.eventually(lambda: self.session()["retry"] > time.time())
        time.sleep(.2)
        self.assertEqual(len(self.received()), 1)

    def test_hung_turn_is_abandoned_without_consuming_twice(self):
        self.configure(turn_timeout=.25)
        self.behavior.write_text("hang")
        self.end_human("waiting")
        self.cli("send", "target", "hang exactly once")
        self.eventually(lambda: self.session().get("error") == "Codex turn timed out")
        self.assertFalse(self.session()["events"])
        self.assertEqual(len(self.received()), 1)

    def test_daemon_crash_recovers_inflight_once(self):
        hold = self.root / "hold"
        hold.touch()
        self.end_human("waiting")
        self.cli("send", "target", "survive the crash")
        self.eventually(self.received)
        log = self.root / "logs" / "daemon.jsonl"
        starts = lambda: [row for row in rows(log) if row["event"] == "start"]
        os.kill(starts()[-1]["pid"], signal.SIGKILL)
        self.eventually(lambda: len(starts()) == 2)
        self.assertEqual(len(self.received()), 1)
        hold.unlink()
        self.delivery("survive the crash")


if __name__ == "__main__":
    if sys.argv[1:2] == ["exec"]:
        fake()
    else:
        unittest.main()
