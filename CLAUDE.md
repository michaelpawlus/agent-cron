# CLAUDE.md — agent-cron

## Built on typer-duo

This CLI uses [`typer-duo`](https://github.com/michaelpawlus/typer-duo)'s `DuoApp` (see `agent_cron/cli.py`). `DuoApp` auto-injects `--json` on every subcommand, routes JSON to stdout / human output to stderr, and surfaces structured errors via `DuoError`. When adding a new subcommand:

- `return` a JSON-serializable value (dict/list/str) — typer-duo handles both output modes.
- For human formatting that differs from the auto-format, define a sibling `format_<func_name>(result) -> str` in the same module.
- For non-zero exits with a *simple* error, raise `DuoError(msg, code=N, details={...})`.
- For non-zero exits with a *rich result payload* (e.g. workflow failure), use the local `_emit_result_and_exit` helper.

agent-cron is the first reference adopter; treat it as the canonical example.

## What this repo is

`agent-cron` is the scheduling and observability layer for headless Claude Code workflows on this machine. Other personal-use projects (`morning-brief`, `newsandideas`, etc.) own their prompts and CLAUDE.md context; `agent-cron` owns the headless plumbing: invoking `claude -p`, writing manifests, firing failure notifications, and (eventually) dispatching on a schedule.

It is **not** an autonomous agent. The intelligence layer is the *consumer* workflow's Claude Code session. `agent-cron` is the wrapper.

## Trust-ladder discipline

Every workflow has a `phase` (1–4). Never skip rungs:

1. Manual + visible (interactive Claude Code)
2. Headless, human-triggered (`agent-cron run`)
3. Scheduled, supervised (`agent-cron dispatch`, Phase-3+ only)
4. Set-and-forget

The framework enforces this — `dispatch` ignores anything below Phase 3. The manual path (`run`) always works regardless of phase.

## Failure-loud philosophy

Successful runs produce a quiet file. Failed runs MUST fire a Windows toast. Silent failure is the cardinal sin. When editing this codebase:

- Never widen the definition of "success" — exit 0 + expected output present + above `expected_output_min_bytes`.
- Never swallow exceptions in the runner without writing a manifest or firing a notification.
- If you add a new notification channel, plug it into `notifier.notify_failure`, do not bypass it.

## Layout

```
agent_cron/
  cli.py          # Typer commands: run, list, status, enable, disable, promote, dispatch
  config.py       # Workflow YAML schema + discovery + path expansion
  runner.py       # claude -p subprocess wrapper, prompt via stdin
  manifest.py     # per-run JSON manifest (append-only history)
  notifier.py     # Windows toast via wsl-notify-send, with sentinel fallback
  tripwires.py    # quantitative pull-back evaluation
  dispatcher.py   # scheduler entry point + tiny cron matcher
workflows/        # *.yaml — one per workflow
logs/<workflow>/  # per-run .log and .json + NOTIFIER_BROKEN sentinel
```

## Conventions

- **CLI-by-default**: every command supports `--json` (stdout). Human output to stderr. Errors as `{"error": "...", "code": N}`.
- **Prompt files are not duplicated here.** Each workflow's prompt lives in the consumer project's repo (`working_dir`/`prompt_file`). This keeps prompt evolution in the right git history.
- **YAML is the source of truth.** `agent-cron enable/disable/promote` writes back to the workflow YAML.
- **Manifests are append-only.** Never rewrite or delete past run JSON files in normal operation.
- **Path expansion**: `${VAR}` env vars and `{date}` (today's ISO date) are expanded in `expected_output`. See `Workflow.expand_expected_output`.

## Triage

When a tripwire fires or a Windows toast lands, run `agent-cron logs failures --since 7d` first. It is the canonical entry point for failure triage — non-zero exits across every workflow, newest-first, with `--include-silent` to surface exit-0-but-no-output runs the toast also catches. Both `logs` commands support `--json` so the same triage path works from a Claude Code session.

## Don't add (initial build is intentionally minimal)

- Retry logic in the runner — failed workflows notify and stop.
- Multi-channel notifications — Windows toast first; revisit when it proves insufficient.
- A web dashboard — `agent-cron status` is the dashboard.
- API-based / cloud variants — `agent-cron` is local-headless only.
- Cross-machine state sync.

## Related

- `~/projects/typer-duo/` — dual-output Typer library. The CLI here uses plain Typer for the initial build; adopting `typer-duo` is a follow-up.
- `~/projects/chief-of-staff/` — first consumer (morning-brief workflow).
