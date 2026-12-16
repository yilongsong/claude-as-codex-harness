"""Paths and executable discovery shared by the harness CLIs."""

import os
import platform
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(os.getenv("CODEX_HARNESS_HOME") or Path.home() / ".claude-as-codex-harness").expanduser().resolve()
CODEX_HOME = Path(os.getenv("CODEX_HOME") or "~/.codex").expanduser().resolve()
BIN = Path(__file__).resolve().parents[1] / "bin"


def codex_binary(override=None):
    requested = override or os.getenv("CODEX_BIN")
    found = shutil.which(requested or "codex")
    if found:
        return str(Path(found).absolute())
    if requested:
        raise ValueError(f"Codex executable was not found: {requested}")
    arch = platform.machine()
    target = f"macos-{arch.replace('arm64', 'aarch64')}" if sys.platform == "darwin" else f"linux-{arch}"
    candidates = [path for base in (".vscode-server", ".vscode")
                  for path in Path.home().glob(f"{base}/extensions/openai.chatgpt-*/bin/{target}/codex")
                  if os.access(path, os.X_OK) and path.is_file()]
    if not candidates:
        raise ValueError("Codex CLI not found. Set CODEX_BIN or add codex to PATH.")
    return str(max(candidates, key=lambda p: tuple(map(int, re.findall(r"\d+", p.parents[2].name)))))
