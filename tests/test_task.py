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
        self.work = Path(temp.name).resolve()
        self.root = self.work / "state"
        self.fake = self.work / "fake codex"
        self.fake.write_text(FAKE)
        self.fake.chmod(0o700)
        self.brief = self.work / "brief"
        self.env = os.environ.copy()
        for key in ("CODEX_TASK_MODEL", "CODEX_TASK_EFFORT"):
            self.env.pop(key, None)
        self.codex_home = self.work / "codex-home"
        self.codex_home.mkdir()
        self.env.update(HOME=temp.name, CODEX_HOME=str(self.codex_home), CODEX_BIN=str(self.fake),
                        CODEX_HARNESS_HOME=str(self.root))
        self.brief.write_text("ASK")

    def cli(self, *args, check=True):
        return subprocess.run([BIN / "codex-task", *args], cwd=self.work, env=self.env,
                              capture_output=True, text=True, check=check, timeout=10)

    def launch(self, *args):
        return Path(self.cli("run", self.brief, "--cwd", self.work, *args).stdout.splitlines()[0])

    def calls(self):
        return [json.loads(line) for line in (self.work / "calls").read_text().splitlines()]

    def configure_models(self):
        cache = self.codex_home / "models_cache.json"
        cache.write_text(json.dumps({"models": [
            dict(slug=slug, default_reasoning_level=default,
                 supported_reasoning_levels=[{"effort": effort} for effort in levels.split()])
            for slug, default, levels in [("test-base", "medium", "low medium high"),
                                           ("test-deep", "high", "low high xhigh max ultra")]
        ]}))
        (self.codex_home / "config.toml").write_text(
            'model = "test-base" # Default model\nmodel_reasoning_effort = \'medium\'\n'
            '[profiles.other]\nmodel = "test-deep"\nmodel_reasoning_effort = "ultra"\n')
        return cache

    def configure_harness(self, **config):
        self.root.mkdir(exist_ok=True)
        (self.root / "config.json").write_text(json.dumps(config))

    def assert_call_settings(self, call, model, effort):
        self.assertEqual(call[call.index("-m") + 1] if "-m" in call else None, model)
        self.assertEqual(next((json.loads(arg.partition("=")[2]) for arg in call
                               if arg.startswith("model_reasoning_effort=")), None), effort)

    def test_models_listing_with_and_without_cache(self):
        cache = self.configure_models()
        self.configure_harness(model="test-deep", effort="max",
                               presets={"quick": {"effort": "low"}, "deep": {"model": "test-deep", "effort": "ultra"}})
        self.env["CODEX_BIN"] = str(self.work / "absent")
        output = self.cli("models").stdout
        self.assertRegex(output, r"test-base +low, medium, high +medium +Codex default \(medium\)")
        self.assertRegex(output, r"test-deep +low, high, xhigh, max, ultra +high +Harness default \(max\)")
        self.assertIn("preset deep (ultra), preset quick (low)", output)
        cache.unlink()
        output = self.cli("models").stdout
        self.assertIn("No Codex models cache", output)
        for label in ("test-base", "test-deep", "Codex default (medium)", "Harness default (max)", "preset quick (low)"):
            self.assertIn(label, output)

    def test_effort_validation_and_unknown_model_warning(self):
        cache = self.configure_models()
        args = ("run", self.brief, "--cwd", self.work)
        bad = self.cli(*args, "--effort", "ultra", check=False)
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("test-base", bad.stderr)
        self.assertIn("Valid efforts: low, medium, high", bad.stderr)
        self.assertFalse(self.root.exists())
        self.launch("--model", "test-deep", "--effort", "ultra", "--wait")
        self.assert_call_settings(self.calls()[-1], "test-deep", "ultra")
        unknown = self.cli(*args, "--model", "test-new", "--effort", "future", "--wait")
        self.assertIn("Warning: model 'test-new'", unknown.stderr)
        self.assert_call_settings(self.calls()[-1], "test-new", "future")
        cache.unlink()
        self.launch("--effort", "future", "--wait")
        self.assert_call_settings(self.calls()[-1], None, "future")

    def test_presets_and_default_precedence(self):
        self.configure_models()
        inherited = self.launch("--wait")
        self.assert_call_settings(self.calls()[-1], None, None)
        self.assertIn("model test-base, effort medium", self.cli("status", inherited).stdout)
        self.configure_harness(model="test-deep", effort="max",
                               presets={"deep": {"model": "test-deep", "effort": "ultra"}, "quick": {"effort": "low"}})
        self.launch("--wait")
        self.assert_call_settings(self.calls()[-1], "test-deep", "max")
        self.env.update(CODEX_TASK_MODEL="test-base", CODEX_TASK_EFFORT="medium")
        self.launch("--wait")
        self.assert_call_settings(self.calls()[-1], "test-base", "medium")
        self.launch("--preset", "quick", "--wait")
        self.assert_call_settings(self.calls()[-1], "test-base", "low")
        self.launch("--preset", "deep", "--wait")
        self.assert_call_settings(self.calls()[-1], "test-deep", "ultra")
        self.launch("--preset", "deep", "--model", "test-base", "--effort", "high", "--wait")
        self.assert_call_settings(self.calls()[-1], "test-base", "high")
        missing = self.cli("run", self.brief, "--cwd", self.work, "--preset", "missing", check=False)
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("Unknown preset 'missing'", missing.stderr)

    def test_reply_overrides_recorded_for_each_round(self):
        self.configure_models()
        self.configure_harness(presets={"deep": {"model": "test-deep", "effort": "ultra"}})
        self.brief.write_text("FAIL")
        run = self.launch("--model", "test-base", "--effort", "low", "--wait")
        self.brief.write_text("Retry")
        self.cli("reply", run, self.brief, "--preset", "deep", "--effort", "max", "--wait")
        bad = self.cli("reply", run, self.brief, "--effort", "medium", check=False)
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("Valid efforts: low, high, xhigh, max, ultra", bad.stderr)
        self.env.update(CODEX_TASK_MODEL="test-base", CODEX_TASK_EFFORT="medium")
        self.cli("reply", run, self.brief, "--wait")
        expected = [("test-base", "low"), ("test-deep", "max"), ("test-deep", "max")]
        for call, (model, effort) in zip(self.calls(), expected, strict=True):
            self.assert_call_settings(call, model, effort)
        records = json.loads((run / "meta.json").read_text())["rounds"]
        self.assertEqual([(record["model"], record["effort"]) for record in records], expected)
        status = self.cli("status", run).stdout
        for number, (model, effort) in enumerate(expected, 1):
            self.assertIn(f"round {number}: model {model}, effort {effort}", status)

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

    def test_reply_to_run_with_legacy_round_metadata(self):
        run = self.launch("--model", "test-base", "--effort", "low", "--wait")
        path = run / "meta.json"
        meta = json.loads(path.read_text())
        for key in ("model", "effort"):
            del meta["rounds"][0][key]
        path.write_text(json.dumps(meta))
        self.cli("reply", run, self.brief, "--model", "test-deep", "--effort", "high", "--wait")
        status = self.cli("status", run).stdout
        self.assertIn("round 1: model test-base, effort low", status)
        self.assertIn("round 2: model test-deep, effort high", status)

    def test_failed_exit_and_mode(self):
        self.brief.write_text("FAIL")
        run = self.launch()
        self.assertIn("failed (round 1", self.cli("wait", run).stdout)
        self.assertEqual((run / "exit1").read_text().strip(), "9")
        self.assertEqual(self.cli("mode").stdout.strip(), "Codex off")

    def test_mode_reads_codex_model_effort(self):
        self.configure_models()
        self.assertEqual(self.cli("mode").stdout.strip(), "Codex off")
        self.assertEqual(self.cli("mode", "on").stdout.strip(), "Codex test-base medium")
        self.assertEqual(self.cli("mode", "test-deep", "xhigh").stdout.strip(), "Codex test-deep xhigh")
        self.assertEqual(json.loads((self.root / "config.json").read_text())["effort"], "xhigh")
        # No harness effort: Codex's own config effort applies, as it does for a run.
        self.assertEqual(self.cli("mode", "test-deep").stdout.strip(), "Codex test-deep medium")
        self.assertNotEqual(self.cli("mode", "test-base", "ultra", check=False).returncode, 0)
        self.assertEqual(self.cli("mode", "off").stdout.strip(), "Codex off")
        (self.root / "MODE").write_text("heavy\n")  # older installs
        self.assertEqual(self.cli("mode").stdout.strip(), "Codex test-deep medium")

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
