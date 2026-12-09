import os
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

CLI = Path(__file__).resolve().parents[1] / "bin" / "codex-mail"


class MailTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.state = self.home / "state"
        self.env = os.environ | dict(HOME=temp.name, CODEX_HARNESS_HOME=str(self.state))

    def cli(self, *args, body=None, check=True):
        return subprocess.run([CLI, *args], env=self.env, input=body, text=True,
                              check=check, capture_output=True, timeout=5)

    def test_watch_read_and_order(self):
        with subprocess.Popen([CLI, "watch", "manager", "--timeout", "4"], env=self.env,
                              stdout=subprocess.PIPE, text=True) as watcher:
            with self.assertRaises(subprocess.TimeoutExpired):
                watcher.wait(.15)
            path = Path(self.cli("send", "manager", "--from", "worker", "--subject", "Review", "-", body="first body").stdout.strip())
            self.assertEqual(watcher.communicate(timeout=4)[0].strip(), str(path))
            self.assertEqual(watcher.returncode, 0)
        source = self.home / "update with spaces"
        source.write_text("second body")
        other = Path(self.cli("send", "manager", "--subject", "Update", source).stdout.strip())
        self.assertEqual(self.cli("list").stdout.strip(), "manager\t2")
        read = self.cli("read", "manager").stdout
        self.assertIn("From: worker\nTo: manager\nSubject: Review", read)
        self.assertLess(read.index("first body"), read.index("second body"))
        for msg in (path, other):
            self.assertFalse(msg.exists())
            self.assertTrue((msg.parent / "done" / msg.name).is_file())
        self.assertEqual(self.cli("read", "manager").stdout, "")
        self.assertEqual(self.cli("watch", "manager", "--timeout", "0", check=False).returncode, 1)

    def test_partial_message_is_invisible(self):
        with subprocess.Popen([CLI, "send", "worker"], env=self.env,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as writer:
            prefix = b"a" * (256 * 1024)
            writer.stdin.write(prefix)
            writer.stdin.flush()
            folder = self.state / "mailbox" / "to-worker"
            self.assertTrue(list(folder.glob("*.tmp")))
            self.assertEqual(self.cli("read", "worker").stdout, "")
            self.assertEqual(self.cli("watch", "worker", "--timeout", ".1", check=False).returncode, 1)
            path = Path(os.fsdecode(writer.communicate(b"complete", timeout=4)[0]).strip())
        self.assertEqual(path.read_bytes().partition(b"\n\n")[2], prefix + b"complete")
        self.assertFalse(list(folder.glob("*.tmp")))

    def test_parallel_senders_and_readers(self):
        with ThreadPoolExecutor(4) as executor:
            paths = list(executor.map(lambda n: Path(self.cli("send", "worker", body=f"message {n}.").stdout.strip()), range(10)))
            reads = list(executor.map(lambda _: self.cli("read", "worker").stdout, range(2)))
        self.assertEqual(len(set(paths)), 10)
        for n in range(10):
            self.assertEqual("".join(reads).count(f"message {n}."), 1)
        self.assertNotEqual(self.cli("send", "../escape", body="", check=False).returncode, 0)
