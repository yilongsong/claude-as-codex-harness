import os
import subprocess
import tempfile
import unittest
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1]


class InstallTest(unittest.TestCase):
    def test_install_reinstall_uninstall(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            prefix = home / "lab commands"
            env = dict(HOME=temp, PREFIX=str(prefix), PATH=os.defpath)

            def script(name, *args, check=True):
                return subprocess.run(["bash", PACKAGE / name, *args], env=env, check=check,
                                      text=True, capture_output=True)

            skill = home / ".claude/skills/claude-as-codex-harness/SKILL.md"
            state = home / ".claude-as-codex-harness"
            self.assertIn("@reboot", script("install.sh", "--dry-run").stdout)
            self.assertEqual(list(home.iterdir()), [])
            prefix.mkdir()
            task = prefix / "codex-task"
            task.write_text("existing command")
            self.assertNotEqual(script("install.sh", check=False).returncode, 0)
            self.assertEqual(task.read_text(), "existing command")
            task.unlink()
            script("install.sh")
            script("install.sh")
            for command in (PACKAGE / "bin").iterdir():
                self.assertEqual((prefix / command.name).readlink(), command)
            self.assertEqual(skill.readlink(), PACKAGE / "skill/SKILL.md")
            mail = prefix / "codex-mail"
            mail.unlink()
            mail.symlink_to("/bin/true")
            (state / "runs/keep").write_text("result")
            script("uninstall.sh")
            self.assertFalse(task.is_symlink())
            self.assertFalse((prefix / "autopilot").is_symlink())
            self.assertFalse(skill.is_symlink())
            self.assertEqual((state / "runs/keep").read_text(), "result")
            script("uninstall.sh", "--purge")
            self.assertFalse(state.exists())
            self.assertEqual(mail.readlink(), Path("/bin/true"))
