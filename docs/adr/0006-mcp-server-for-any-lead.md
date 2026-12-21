# 0006: An MCP server, so any MCP client can lead

- **Status:** accepted
- **Date:** 2026-12-17

## Context
ADR 0004 said "no MCP server for now": AI leads would drive the CLI with `--json`, Claude Code through the plugin and the others through a procedure file. It named "leads need an MCP server" as a reason to revisit.

On 2026-12-17 the human asked for one, so that Codex, Gemini CLI, Cursor and Claude Desktop can lead as well as Claude Code. Some of these clients run no shell, or run it only behind approval prompts. All of them can call MCP tools.

The MCP spec has two eras:
- 2026-07-28 is stateless. A client probes with `server/discover`, and each request carries its protocol version in `_meta`.
- Earlier versions (2025-11-25 and before) open with `initialize`, then `notifications/initialized`, and have `ping`.

Clients in use today still speak the earlier versions.

**Numbering:** ADR 0005 is the live view as a local web page (PR #9), and its ACs are F13, so this server is ADR 0006 and F14.

## Decision
- **Command:** `chargehand mcp [--repo P]` is a stdio MCP server for one repository (SPEC §4.9, F14).
- **No dependency:** it's written with the standard library only, like the rest of the runtime.
- **Both eras:** it answers `initialize` and `ping` (2025-11-25, 2025-06-18, 2025-03-26), and `server/discover` with per-request `_meta` versions (2026-07-28).
- **Tools:**
  - Each tool runs one CLI command, `python -m chargehand --repo <repo> --json <command>`, as a child through `proc`. It gets its own process group, a time limit, and the group killed when it ends.
  - The server holds no Chargehand logic. Refusals, exit codes and output are the CLI's, and so is the `--json` shape. `dispatch`, `review`, `accept`, `reject` and `cancel` gained a JSON output for this.
  - A child process also keeps signal handling where it works: `run`, `accept` and `doctor` stop at safe points on SIGTERM, which Python allows only in a main thread.
- **Tool set:** `tickets`, `frontier`, `status`, `show`, `dispatch`, `wait`, `run`, `review`, `accept`, `reject`, `cancel`, `doctor`, `usage`, `models` and `pick`.
- **Left out:**
  - `init` writes `chargehand.toml`, which only the human edits.
  - `clean` and `mark-done` change records the human should decide on.
  - `doctor --live` spends quota, and `models --refresh` runs the agent's CLI.
  - There is no push, no command runner, and no tool that names an agent or a binary.
- **Waiting:**
  - `wait` and `run` block as on the CLI, capped at an hour per call, with no polling helpers.
  - `notifications/cancelled` and the end of stdin stop a call's process group: SIGTERM, then SIGKILL after 5 seconds.
  - `dispatch`, `review`, `reject`, `cancel` and `pick` are short and not safe to interrupt, so a cancel lets them finish and only drops the response.
- **Claude Code:** the plugin and the `/chargehand` skill stay its primary lead. The server is for everything else, and for Claude Code users who prefer tools to Bash.

## Consequences
- **ADR 0004:** this replaces its "There's no MCP server for now." Its other rules stand:
  - the server calls no model;
  - `run` never reviews;
  - every provider's rules still apply to workers.
- **Bypassing the guard hook:** a lead with only these tools can't push, can't edit `chargehand.toml` and can't start `agy` directly. A client that also has a shell can still do those things. The plugin's guard hook covers only Claude Code.
- **Cost of a call:** each call pays one Python start, about 0.1 to 0.3 seconds, for one code path and one set of exit codes.
- **Client timeouts:** clients enforce their own tool timeouts, and Codex defaults to 60 seconds. The README shows how to raise them for `wait` and `run`.
- **Revisit when:**
  - the 2027-03-30 MCP revision changes cancellation or long-running calls; its tasks or `subscriptions/listen` might replace blocking calls;
  - a client needs a remote (HTTP) transport, which this server doesn't have.
