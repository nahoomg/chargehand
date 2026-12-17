# 0004: Several agent CLIs as workers, each used by its provider's rules

- **Status:** accepted
- **Date:** 2026-12-13

## Context
Phase 5's trial runs `agy` workers only. On 2026-12-13 the human asked for Chargehand to become a general orchestrator:
- workers on Codex, Claude, Gemini CLI or any CLI that takes a prompt, as well as `agy`;
- each task routed to an agent with the right skill, for example images to an agent that can make them;
- a way to run a feature with no AI lead.

The human chose to start after the trial, with an autopilot and a live terminal view, and without an MCP server for now.

Each provider sets its own rules (docs/RESEARCH.md, "Several agents"):
- Google's are in ADR 0001.
- Anthropic allows subscription sign-in only for ordinary use of Claude Code and its own apps. A product that drives Claude must use an API key.
- OpenAI documents `codex exec` for scripts and CI.

Tools such as Bernstein already run many CLIs in parallel. What Chargehand adds is the safety around each run.

## Decision
- **Kinds of worker:** `agy`, `codex`, `claude`, `gemini`, and `command`, which covers any CLI that takes a prompt.
  - Each is the provider's unmodified binary, run through its documented headless mode.
  - Each runs in a run clone, with the sandbox, the watchdog and the gates, as `agy` does today.
- **Accounts:** one account per provider, signed in by its owner through that provider's own CLI.
  - Chargehand never reads, copies or forwards any provider's credentials or state directory, and never calls a provider's endpoints itself.
  - There's no switching or pooling of accounts within a provider. ADR 0001's rule now covers every provider.
- **Quota routing:** routing across providers is allowed. When one agent is in a quota cooldown, a ticket can go to another provider's agent with the same skill. It never goes to a second account of the same provider.
- **Claude workers:** a `claude` worker runs only with `auth = "api_key"`.
  - Like `agy`'s API-key mode, this passes through the one variable named by `api_key_env`.
  - `doctor` and `dispatch` refuse a `claude` agent without it.
  - The human's own Claude Code session may still lead on their subscription and use its built-in subagents. That's ordinary use of Claude Code, and Chargehand doesn't drive it.
- **Environment:** a worker never gets another provider's credential variables. It gets its own provider's API-key variable only in API-key mode.
- **Skills:**
  - Agents declare skills in config, named the way A2A agent cards name them: `code`, `review`, `image`, `research`, or custom names.
  - A ticket can name an agent or the skill it needs.
  - The routing is deterministic, with no model in the scheduler.
- **Leads:**
  - An AI lead drives the CLI with `--json`: Claude Code through the plugin, and Codex, Gemini CLI or `agy` through a procedure file.
  - `chargehand run` is an autopilot that needs no AI lead.
  - There's no MCP server for now. (Replaced by ADR 0006 on 2026-12-17: `chargehand mcp`.)
- **Adding agents:** the set grows only through adapters for official CLIs. ACP may later serve as a transport for more of them.

## Consequences
- **AC3.1 changes:** a worker may get its own provider's API-key variable when its agent uses API-key auth, and nothing else's.
- **Work per adapter:** each one needs:
  - a spike against the real CLI: quota and auth messages, soft denials, output format, and behavior inside bwrap, since Codex and Claude Code have sandboxes of their own;
  - a fake binary for tests;
  - its own classification patterns and cooldown.
- **Cost:** Claude workers are billed to the API key. Chargehand never uses the human's Claude subscription.
- **More terms to track:** re-check each provider's terms before every release. Revisit this ADR if any of these happens:
  - a provider forbids third-party tools from driving its CLI headless;
  - Anthropic allows subscription use for local orchestration of Claude Code;
  - leads need an MCP server.
