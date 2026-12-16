# claude-as-codex-harness

Claude Code can hand work to Codex so worker turns spend Codex tokens. Claude can follow up on the same thread, and Codex can send questions or results back to Claude.

## Install

On Linux or macOS, use Bash, Python 3.10+, Claude Code, and a signed-in Codex CLI. Clone from your lab's repository URL:

```sh
git clone "$REPO_URL" claude-as-codex-harness
cd claude-as-codex-harness
bash install.sh
export PATH="$HOME/.local/bin:$PATH"
```

Keep the clone in place. Set `PREFIX` to choose a different command directory and add it to PATH. State lives in `~/.claude-as-codex-harness` unless you set `CODEX_HARNESS_HOME`. To reuse existing autopilot state, set `AUTOPILOT_HOME="$HOME/.codex-autopilot"`.

## Use

In Claude Code, say:

- “use Codex for this: add a regression test for empty input.”
- “Codex gpt-6.2-sol high” (or “Codex off”)
- “ask Codex to follow up: run the test on the old implementation too.”

| Command | What it does |
|---|---|
| `codex-task` | Claude sends a brief, waits for a result, and replies on the same Codex thread. |
| `autopilot` | A saved Codex worker resumes when work, a message, or a job is ready. |
| `codex-mail` | Codex sends to a named inbox. A background watch wakes Claude. |

For long-running workers, copy the [autopilot instructions](codex/AGENTS_SNIPPET.md) into the project's AGENTS.md.

`codex-task models` shows available models and efforts. Put defaults and presets in `$CODEX_HARNESS_HOME/config.json`.
```json
{"model": null, "effort": null,
 "presets": {"quick": {"effort": "low"},
             "deep": {"effort": "xhigh"}}}
```
For new runs, explicit flags beat `--preset`, then `CODEX_TASK_MODEL` / `CODEX_TASK_EFFORT`, then harness defaults, then Codex defaults.
On `codex-task reply`, flags and presets update the saved settings for this and later rounds. `codex-task status RUN` shows the settings by round.

## Delegation setting

`codex-task mode` prints one line: `Codex MODEL EFFORT` when delegation is on, or `Codex off`.

- `codex-task mode MODEL [EFFORT]` turns delegation on and sets the default model and effort for new runs.
- `codex-task mode on` turns it on with the current defaults; `codex-task mode off` turns it off.
- On: Claude gives Codex self-contained tasks that need substantial reading or roughly 15+ tool calls, and keeps decisions,
  talking with you, and checking results. Off: Claude delegates only when you ask.

## Safety

- One-shot tasks default to the `workspace-write` sandbox. Writes are limited to the task folder and `/tmp`, with no network. Each explicit `--add-dir` grants another writable folder.
- Claude Code may refuse to launch `danger-full-access`. Do not work around that refusal.
- The delegating session must inspect the changes and rerun the relevant check before relying on the result.

## Limitations

- An open VS Code Codex panel holds the thread's writer lock. Reload the window to release it.
- Codex cannot reach Claude Code's own messaging. Claude must watch the mailbox to wake on a reply.
- Autopilot reuses each thread's model, effort, and permissions by default, and defers if it cannot reproduce them. Use `autopilot set NAME --model M --effort E` to override either field or `autopilot set NAME --clear` to use the latest rollout settings again.

## Uninstall

Run `bash uninstall.sh` with the same `PREFIX`. Add `--purge` to delete the harness state directory and its contents.

## Tests

Run `python3 -m unittest discover -v tests`. The tests use fake Codex executables and temporary directories.
