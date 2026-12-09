import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import rollouts  # noqa: E402


def entry(path, access, special=None):
    if special:
        return {"path": {"type": "special", "value": {"kind": special}}, "access": access}
    return {"path": {"type": "path", "path": path}, "access": access}


class PermissionTests(unittest.TestCase):
    def test_workspace_write_with_duplicated_writable_roots(self):
        cwd, extra = "/work/project", "/work/inbox"
        sandbox = {"type": "workspace-write", "writable_roots": [extra], "network_access": False}
        entries = [entry(None, "read", "root"), entry(cwd, "write"), entry(extra, "write"), entry(extra, "write"),
                   entry(None, "write", "slash_tmp"), entry(None, "write", "tmpdir")]
        for root in (cwd, extra):
            for name in (".git", ".agents", ".codex", ".aws"):
                entries.append(dict(entry(f"{root}/{name}", "read"), missing_path_behavior="skip"))
        profile = {"type": "managed", "network": "restricted", "file_system": {"type": "restricted", "entries": entries}}
        self.assertTrue(rollouts.standard_profile("workspace-write", {"cwd": cwd}, sandbox, profile))


if __name__ == "__main__":
    unittest.main()
