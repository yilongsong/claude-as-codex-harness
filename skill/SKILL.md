---
name: claude-as-codex-harness
description: Delegate to Codex when asked or when the delegation mode calls for it. Use for same-thread follow-ups, persistent workers, and mailbox replies.
---

For `/claude-as-codex-harness`, use the user's task or mode request. Check `codex-task mode` before choosing who does the work. Set the mode only when asked.

`codex-task mode` prints `Codex MODEL EFFORT` (on) or `Codex off`. Refer to the setting in those words, not in code words.

- Off: delegate only on request.
- On: delegate self-contained tasks with substantial reading or roughly 15+ tool calls. Claude keeps decisions, user communication, and verification.
- To change it when asked: `codex-task mode off`, `codex-task mode on`, or `codex-task mode MODEL [EFFORT]`.

1. Write a brief with the goal, working directory, inputs, allowed changes, deliverable, and acceptance check.
2. Run `codex-task run BRIEF.md --cwd DIR` and save its printed path as `run`. Use `codex-task wait "$run"` in a background Bash shell to wake Claude when the round ends.
3. Read the reported status and `finalN.md`. To answer a blocked worker or request changes, run `codex-task reply "$run" FOLLOWUP.md` and wait again.
4. Inspect the changed files and rerun the key check before reporting success.

Leave defaults for ordinary work. Use `--effort low` or a quick preset for mechanical edits and lookups.
Use `--effort high` or `xhigh` for hard debugging, design or proofs. Escalate effort on `codex-task reply` after a failed round.
Run `codex-task models` to see available settings and presets.

For long-running work, use `autopilot attach THREAD_UUID --name worker` and `autopilot send worker --from manager "Next task"`. The worker needs the project's autopilot status instructions and write access to its supervisor state.

For unsolicited replies, start `codex-mail watch manager` in a background Bash shell. If authorized, grant the one-shot worker `--add-dir "${CODEX_HARNESS_HOME:-$HOME/.claude-as-codex-harness}/mailbox/to-manager"` after the watch creates the inbox.
Ask the worker to use `codex-mail send manager --from worker MESSAGE.md`. On wake, run `codex-mail read manager`, handle the messages, and rearm the watch.
