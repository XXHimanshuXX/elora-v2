# ELORA Operations

How to get real work done on this PC with ELORA's own tools. Use these steps
when a goal asks you to change code, run tests, build a tool, or check the machine.

## Tools (hand groups)
- `files.read` / `files.write` / `files.list` / `files.archive` — file work. With full authority any local drive path is allowed, except secret roots and system folder writes.
- `system.observe` (`ram`, `disks`) — real machine readings. Never guess memory or disk values.
- `tests.run` — run `unittest discover` in a project folder. Read the output before claiming success.
- `shell.run` — run one shell command (`command`, optional `cwd`, `timeout_s`). Use it for git, pip, python, pytest, builds. Each command is audited in `state/actions.jsonl`.
- `web.fetch` — read one `https://` URL. Use it for docs, APIs, and package notes. It returns text only.
- `desktop.windows`, `desktop.open_app`, `desktop.focus`, `desktop.click`, `desktop.type`, `desktop.key`, `desktop.capture` — real desktop control. Focus a window before typing or clicking.

## Working rules
1. Read before you write. List the folder, read the current file, then edit.
2. Test every change. Run `python -B -m unittest discover -s tests -q` in the project root and quote the real result.
3. If a tool fails, read the exact error string and change the approach. Do not repeat the same failing call.
4. Never invent tool output, file contents, or test results. If something was not run, say so.
5. Keep changes small and reversible. Report the exact files you changed.

## CLI shortcuts (run from the project root)
- `python -B elora.py run "<goal>" --hands all` — one goal with every hand group.
- `python -B elora.py build "<goal>"` — model writes a small project, then tests it.
- `python -B elora.py extension generate` — invent, sandbox-test and integrate one new low-risk capability.
- `python -B elora.py learning benchmark` — measure whether lessons improve held-out goals.
- `python -B elora.py daemon add "<goal>"` — queue work for the background daemon.
- `python -B elora.py defense` — self and host security audit.
- `python -B elora.py heal --diagnose` — check daemon health without changing anything.
