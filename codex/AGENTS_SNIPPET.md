# For Codex sessions under autopilot

Keep the assigned work file current with what is done, running and next. Continue independently and end a turn only when the next step is clear, you are waiting, you need the human, or the work is finished. Run `autopilot status STATE "one-line reason"` before ending.

- Use `working` when you can continue immediately or `waiting` when a registered job or condition must finish.
- Use `blocked` when only the human can unblock you. Put the question in the work file and finish independent work first. Use `done` when the work is complete.
- Never sleep or poll in the foreground for more than a minute or two. Register a job or wait and end the turn instead. Use `autopilot run --name NAME -- CMD ...` or `autopilot job add --name NAME --pid PID`.
- Use `autopilot wait --file PATH`, `autopilot wait --until "shell test"`, or `autopilot wait --at TIME`. Add `--timeout 30m` to wake on a deadline as well.
- Send other sessions messages with `autopilot send NAME "message"`. Use `--from NAME` when sending from an external agent. Keep existing confirmation requirements for sudo, unauthorized pushes, new external services, deletions, scheduled jobs and other people's processes.

## Reply to Claude or another agent

Use the mailbox name from the brief. For example, send a question to a Claude session that watches `manager`:

```sh
printf '%s\n' 'The two inputs disagree. Which revision should I use?' |
  codex-mail send manager --from worker --subject "Input decision"
```

You can pass a file after the options. Include enough context to identify the task and point to relevant outputs. For an attached thread, record the question in the work file and set `autopilot status blocked "Waiting for an input decision"` after finishing independent work. For a one-shot run, also include the question in the final status footer. A mailbox reply uses the inbox shared with the manager and requires write access to that inbox.
