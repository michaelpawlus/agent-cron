# agent-cron

Scheduled headless Claude Code workflows — failure-loud, observable, and disciplined about the trust ladder.

`agent-cron` runs `claude -p` workflows on a schedule (and on demand). A workflow's prompt, working directory, and expected output live in a single YAML file. Every run writes a structured manifest. Every failure fires a Windows toast.

> **Built on [typer-duo](https://github.com/michaelpawlus/typer-duo).** agent-cron is the first reference adopter of `DuoApp`, the dual-output (JSON to stdout, human to stderr) CLI base class. Every subcommand here supports `--json` for free.

## Why this exists

Several personal workflows (`morning-brief`, `newsandideas`, future weekly-update generators) share the same shape: a Claude Code session reads a project's CLAUDE.md, runs CLI tools and MCP queries, synthesizes, and writes to Obsidian. Automating them one-off creates duplicated plumbing and silent-failure surfaces. `agent-cron` consolidates that plumbing and refuses to fail quietly.

## The trust ladder

Workflows climb four rungs. The discipline is in *not* skipping rungs.

1. **Manual + visible** — interactive Claude Code, full context, human in loop.
2. **Headless, human-triggered** — same headless path Phase 3 will use, but the human runs `agent-cron run <workflow>` and watches.
3. **Scheduled, supervised** — the OS scheduler fires `agent-cron dispatch`; the human checks the result each morning until trust is established.
4. **Set-and-forget** — weeks pass without intervention. Failures interrupt proactively; success is invisible.

A workflow's YAML declares its current `phase`. `agent-cron dispatch` only runs Phase-3+ workflows. `agent-cron run` always works — the manual path is the source of truth.

## Install

```bash
cd ~/projects/agent-cron
uv venv
source .venv/bin/activate
uv pip install -e .
```

Optional but recommended for Phase 3:

```bash
# Windows toast notifications from WSL2
# https://github.com/stuartleeks/wsl-notify-send
```

If `wsl-notify-send` is not on PATH, failed runs drop a `NOTIFIER_BROKEN` sentinel that `agent-cron list` surfaces on the next manual check.

## Commands

```
agent-cron list                       # workflows + last result + tripwire state
agent-cron run <workflow>             # foreground manual trigger
agent-cron status <workflow>          # recent runs, runtime trend, tripwire state
agent-cron enable <workflow>          # set enabled: true in the workflow YAML
agent-cron disable <workflow>
agent-cron promote <workflow> --phase 3
agent-cron dispatch                   # scheduler entry point (runs due workflows)

agent-cron logs tail [--workflow X] [--n 20] [--follow]   # recent manifests, newest-first
agent-cron logs failures --since 7d [--include-silent]    # failed runs in the last window
```

Every command supports `--json`. JSON goes to stdout; human-readable output goes to stderr. Errors as `{"error": "...", "code": N}`.

## Adding a workflow

Create `workflows/<name>.yaml`:

```yaml
name: my-workflow
description: One-line summary
phase: 1                                  # start at the bottom of the ladder
enabled: true
schedule: "0 6 * * *"                     # cron — only consulted at phase >= 3
working_dir: /home/me/projects/consumer-project
prompt_file: prompts/my-workflow.md       # relative to working_dir
expected_output: "${OBSIDIAN_VAULT_PATH}/somewhere/output-{date}.md"
expected_output_min_bytes: 8000
expected_runtime_seconds: 600
tripwires:
  max_silent_failures_30d: 3
  max_runtime_anomalies_30d: 2
  on_trip: disable_and_notify
```

Then climb the ladder:

```bash
agent-cron run my-workflow                       # phase 1: watch it work
# ...two weeks of clean manual runs...
agent-cron promote my-workflow --phase 3         # phase 3: schedule it
```

## Logs and manifests

```
logs/<workflow>/
  2026-05-12T10-00-12Z.log    # full claude stdout/stderr
  2026-05-12T10-00-12Z.json   # structured manifest
  NOTIFIER_BROKEN             # sentinel if a toast ever failed to fire
```

Manifest schema:

```json
{
  "workflow": "morning-brief",
  "run_id": "2026-05-12T10-00-12Z",
  "phase": 2,
  "started_at": "...",
  "ended_at": "...",
  "duration_seconds": 312,
  "exit_code": 0,
  "expected_output": "/path/to/briefing-2026-05-12.md",
  "output_present": true,
  "output_size_bytes": 12151,
  "trigger": "manual"
}
```

## Tripwires

Auto-disable conditions evaluated before each scheduled run:

- **Silent failure** — exit 0 but expected output missing or below `expected_output_min_bytes`. Three in 30 days → auto-disable.
- **Runtime anomaly** — duration > 2× `expected_runtime_seconds`. Two in 30 days → auto-disable.
- **Notifier failure** — a `NOTIFIER_BROKEN` sentinel surfaces in `agent-cron list` until cleared by `enable --acknowledge-trip`.

## Wiring up the scheduler (Phase 3)

Single Windows Task Scheduler entry pointing at:

```
wsl.exe -- ~/projects/agent-cron/.venv/bin/agent-cron dispatch
```

The dispatcher iterates enabled, Phase-3+ workflows whose cron expression matches the current minute and runs the ones that are due.

## Out of scope (initial build)

- API-based / cloud routine variants
- Multi-channel notifications (email, Slack, Obsidian failure log)
- Web UI / dashboard — `agent-cron status` is the dashboard
- Retry logic — failed workflows notify and stop
- Cross-machine sync
