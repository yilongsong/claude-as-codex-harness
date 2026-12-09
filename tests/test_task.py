import json
import os
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BIN = Path(__file__).resolve().parents[1] / "bin"
THREAD = "00000000-0000-4000-8000-000000000002"
FAKE = '''#!/usr/bin/env python3
import json, os, pathlib, sys, time
args = sys.argv[1:]
assert args[0] == "exec" and args[-1] == "-"
prompt = sys.stdin.read()
if args[1] == "resume":
    assert args[-2] == "THREAD" and "-s" not in args and "--sandbox" not in args
    assert "--add-dir" not in args and "-C" not in args
else:
    assert args[args.index("-C") + 1] == os.getcwd()
with open("calls", "a") as out:
    print(json.dumps(args), file=out)
print(json.dumps({"type": "thread.started", "thread_id": "THREAD"}), flush=True)
gate = pathlib.Path("hold")
for _ in range(300):
    if not gate.exists(): break
    time.sleep(.02)
if prompt.endswith("FAIL"):
    sys.exit(9)
status = "blocked" if prompt.endswith("ASK") else "done"
pathlib.Path(args[args.index("-o") + 1]).write_text("STATUS: failed\\nSTATUS: " + status + "\\nSTATUS: failedness\\n")
'''.replace("THREAD", THREAD)


class TaskTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.root = self.work / "state"
        self.fake = self.work / "fake codex"
        self.fake.write_text(FAKE)
        self.fake.chmod(0o700)
        self.brief = self.work / "brief"
        self.env = os.environ.copy()
        self.env.pop("CODEX_TASK_MODEL", None)
        self.env.update(HOME=temp.name, CODEX_BIN=str(self.fake), CODEX_HARNESS_HOME=str(self.root))
        self.brief.write_text("ASK")

    def cli(self, *args, check=True):
        return subprocess.run([BIN / "codex-task", *args], cwd=self.work, env=self.env,
                              capture_output=True, text=True, check=check, timeout=10)

    def launch(self, *args):
        return Path(self.cli("run", self.brief, "--cwd", self.work, *args).stdout.splitlines()[0])

    def calls(self):
        return [json.loads(line) for line in (self.work / "calls").read_text().splitlines()]

    def test_round_trip_and_defaults(self):
        run = self.launch("--wait")
        self.assertEqual(run.parent, self.root / "runs")
        self.assertIn("STATUS:", (run / "brief1.md").read_text())
        self.assertIn("blocked (round 1", self.cli("status", run).stdout)
        self.assertIn(run.name, self.cli("list").stdout)
        self.brief.write_text("Proceed")
        self.assertIn("done (round 2", self.cli("reply", run, self.brief, "--wait").stdout)
        self.assertEqual(json.loads((run / "meta.json").read_text())["thread_id"], THREAD)
        first, second = self.calls()
        self.assertEqual(second[:2], ["exec", "resume"])
        for call in (first, second):
            self.assertNotIn("-m", call)
            self.assertFalse(any(arg.startswith("model_reasoning_effort=") for arg in call))
            self.assertIn('sandbox_mode="workspace-write"', call)
        self.assertEqual((run / "exit2").read_text().strip(), "0")

    def test_settings_and_add_dirs_on_both_rounds(self):
        dirs = [self.work / "extra one", self.work / "extra two"]
        for directory in dirs:
            directory.mkdir()
        self.env["CODEX_TASK_MODEL"] = "test-default"
        run = self.launch("--effort", "high", "--add-dir", dirs[0], "--add-dir", dirs[1], "--wait")
        self.cli("reply", run, self.brief, "--wait")
        first, second = self.calls()
        for call in (first, second):
            self.assertEqual(call[call.index("-m") + 1], "test-default")
            self.assertIn('model_reasoning_effort="high"', call)
        self.assertEqual([first[i + 1] for i, arg in enumerate(first) if arg == "--add-dir"], list(map(str, dirs)))
        roots = next(arg.partition("=")[2] for arg in second if arg.startswith("sandbox_workspace_write.writable_roots="))
        self.assertEqual(json.loads(roots), list(map(str, dirs)))
        self.launch("--model", "override", "--wait")
        self.assertIn("override", self.calls()[-1])

    def test_failed_exit_and_mode(self):
        self.brief.write_text("FAIL")
        run = self.launch()
        self.assertIn("failed (round 1", self.cli("wait", run).stdout)
        self.assertEqual((run / "exit1").read_text().strip(), "9")
        self.assertEqual(self.cli("mode").stdout.strip(), "off")
        for mode in ("max", "heavy", "off"):
            self.cli("mode", mode)
            self.assertEqual(self.cli("mode").stdout.strip(), mode)
            self.assertEqual((self.root / "MODE").read_text().strip(), mode)

    def test_wait_and_overlapping_replies(self):
        hold = self.work / "hold"
        hold.touch()
        run = self.launch()
        self.assertIn("running", self.cli("status", run).stdout)
        self.assertNotEqual(self.cli("reply", run, self.brief, check=False).returncode, 0)
        with subprocess.Popen([BIN / "codex-task", "wait", run], env=self.env, stdout=subprocess.PIPE) as waiter:
            with self.assertRaises(subprocess.TimeoutExpired):
                waiter.wait(.15)
            hold.unlink()
            self.assertIn(b"blocked", waiter.communicate(timeout=5)[0])
        hold.touch()
        try:
            with ThreadPoolExecutor(2) as workers:
                results = list(workers.map(lambda _: self.cli("reply", run, self.brief, check=False), range(2)))
            self.assertEqual(sorted(r.returncode for r in results), [0, 1])
        finally:
            hold.unlink()
            self.cli("wait", run)

    def test_path_discovery(self):
        self.env.pop("CODEX_BIN")
        (self.work / "codex").symlink_to(self.fake)
        self.env["PATH"] = str(self.work) + ":" + self.env["PATH"]
        self.launch("--wait")
        self.assertEqual(len(self.calls()), 1)
