"""Read Codex history and reconstruct supported thread settings."""

import json
import os
import re
from collections import deque
from datetime import datetime
from pathlib import Path
from uuid import UUID

from harness import CODEX_HOME, codex_binary


def events(path, offset=0):
    with open(path, "rb") as file:
        file.seek(offset)
        while line := file.readline():
            if not line.endswith(b"\n"):
                break
            try:
                row = json.loads(line)
                yield file.tell(), row["timestamp"], row["type"], row["payload"]
            except (ValueError, KeyError, TypeError):
                continue


def locate(value=None, cwd=None):
    folder = CODEX_HOME / "sessions"
    if value and Path(value).expanduser().is_file():
        paths = [Path(value).expanduser().resolve()]
    else:
        suffix = f"-{UUID(value)}" if value else "-*"
        paths = sorted(folder.glob(f"*/*/*/rollout-*{suffix}.jsonl"), reverse=True)
    for path in paths:
        if path.stat().st_uid != os.getuid():
            continue
        for _, _, kind, meta in events(path):
            if kind == "session_meta":
                if not cwd or Path(meta["cwd"]).resolve() == cwd:
                    return path, str(UUID(meta["id"])), Path(meta["cwd"]).resolve()
                break
    raise ValueError("No matching Codex rollout in this account")


class Rollout:
    def __init__(self):
        self.offset = 0
        self.inode = None
        self.active = None
        self.end = None
        self.last_agent = ""
        self.settings = {}
        self.started = deque(maxlen=4096)
        self.receipts = {}
        self.rates = {}
        self.latest = None

    def scan(self, path):
        stat = Path(path).stat()
        if self.inode != (stat.st_dev, stat.st_ino) or stat.st_size < self.offset:
            self.__init__()
            self.inode = stat.st_dev, stat.st_ino
        if stat.st_size == self.offset:
            return self
        for self.offset, timestamp, kind, data in events(path, self.offset):
            if kind == "turn_context":
                self.settings = data.copy()
            if kind == "event_msg":
                self.event(datetime.fromisoformat(timestamp.replace("Z", "+00:00")).timestamp(), data)
            elif kind == "response_item" and data.get("type") == "message":
                for item in data.get("content", []):
                    text = item.get("text", "")
                    if data.get("role") == "user" and item.get("type") == "input_text":
                        self.receipt(text)
                    elif data.get("role") == "assistant" and item.get("type") == "output_text" and text:
                        self.last_agent = text
        return self

    def receipt(self, message):
        if marker := re.match(r"Autopilot wake ([0-9a-f]{32})\b", message):
            self.receipts[marker[1]] = self.active

    def event(self, when, data):
        kind = data.get("type")
        if kind in ("task_started", "turn_started"):
            turn = data.get("turn_id") or str(when)
            self.active = self.latest = turn
            self.started.append(when)
        elif kind in ("task_complete", "turn_complete", "turn_aborted"):
            turn = data.get("turn_id") or self.active or str(when)
            if self.active in (None, turn):
                self.active = None
            self.latest = turn
            self.end = turn, when
            self.last_agent = data.get("last_agent_message") or self.last_agent
        elif kind == "thread_settings_applied":
            self.settings.update(data.get("thread_settings", data))
        elif kind == "token_count" and (limits := data.get("rate_limits")):
            self.rates[limits.get("limit_id")] = when, limits
        elif kind == "agent_message":
            self.last_agent = data.get("message") or self.last_agent
        elif kind == "user_message":
            self.receipt(data.get("message", ""))

    def rate_until(self, now):
        retry = 0
        for when, limits in self.rates.values():
            for window in (limits.get("primary"), limits.get("secondary")):
                if window and window.get("used_percent", 0) >= 95:
                    retry = max(retry, window.get("resets_at") or when + 300)
            if limits.get("rate_limit_reached_type"):
                retry = max(retry, when + 300)
        return retry if retry > now else 0


def sandbox_mode(settings):
    sandbox = settings.get("sandbox_policy") or {}
    profile = settings.get("permission_profile") or {}
    mode = settings.get("sandbox_mode") or sandbox.get("type")
    active = (settings.get("active_permission_profile") or {}).get("id")
    if profile.get("type") == "disabled":
        mode = "danger-full-access"
    if active == ":read-only" and not mode:
        mode = "read-only"
    if mode not in ("danger-full-access", "read-only", "workspace-write"):
        raise ValueError("Cannot reproduce this Codex permission profile")
    if mode != "danger-full-access":
        if (sandbox.get("read_only_access") or {}).get("type") not in (None, "full-access"):
            raise ValueError("Cannot reproduce this restricted filesystem profile")
        if profile and not standard_profile(mode, settings, sandbox, profile):
            raise ValueError("Cannot reproduce this custom Codex permission profile")
    elif profile and profile.get("type") != "disabled":
        raise ValueError("Conflicting full-access settings in the rollout")
    return mode


def standard_profile(mode, settings, sandbox, profile):
    def special(kind, access):
        return {"path": {"type": "special", "value": {"kind": kind}}, "access": access}

    expected = [special("root", "read")]
    if mode == "workspace-write":
        roots = {settings.get("cwd"), *(sandbox.get("writable_roots") or [])}
        for root in roots - {None}:
            expected.append({"path": {"type": "path", "path": root}, "access": "write"})
            for name in (".git", ".agents", ".codex", ".aws"):
                expected.append({"path": {"type": "path", "path": str(Path(root) / name)},
                                 "access": "read", "missing_path_behavior": "skip"})
        if not sandbox.get("exclude_slash_tmp"):
            expected.append(special("slash_tmp", "write"))
        if not sandbox.get("exclude_tmpdir_env_var"):
            expected.append(special("tmpdir", "write"))
    fs = profile.get("file_system") or {}
    network = "enabled" if sandbox.get("network_access") else "restricted"
    def normalize(entries):
        # Codex may record a writable root twice; compare entries as a set.
        return sorted({json.dumps(entry, sort_keys=True) for entry in entries})

    return (profile.get("type") == "managed" and profile.get("network") == network
            and fs.get("type") == "restricted"
            and normalize(expected) == normalize(fs.get("entries", [])))


def model_settings(session, settings):
    effort = next((settings[k] for k in ("reasoning_effort", "effort", "model_reasoning_effort")
                   if k in settings), None)
    return dict(model=settings.get("model"), effort=effort) | session.get("model_overrides", {})


def command(session, settings):
    cwd = str(Path(settings.get("cwd", session["cwd"])).resolve())
    approval = settings.get("approval_policy")
    effective = model_settings(session, settings)
    model, effort = effective["model"], effective["effort"]
    if not model or not effort or approval not in ("never", "on-request", "on-failure", "untrusted"):
        raise ValueError("The rollout does not expose reproducible model, effort and approval settings")
    mode = sandbox_mode(settings)
    sandbox = settings.get("sandbox_policy") or {}
    args = [codex_binary(os.getenv("AUTOPILOT_CODEX")), "exec", "--skip-git-repo-check", "-C", cwd, "--model", model,
            "--sandbox", mode, "-c", "analytics.enabled=false"]
    overrides = dict(model_reasoning_effort=effort, approval_policy=approval)
    if reviewer := settings.get("approvals_reviewer"):
        overrides["approvals_reviewer"] = reviewer
    if mode == "workspace-write":
        for key, default in (("writable_roots", []), ("network_access", False),
                             ("exclude_tmpdir_env_var", False), ("exclude_slash_tmp", False)):
            overrides["sandbox_workspace_write." + key] = sandbox.get(key, default)
    for key, value in overrides.items():
        args.extend(["-c", f"{key}={json.dumps(value)}"])
    return args + ["resume", session["id"], "-"]
