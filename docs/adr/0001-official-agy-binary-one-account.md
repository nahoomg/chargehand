# 0001: Workers are the official agy binary, on one account, and credentials are never handled

- **Status:** accepted
- **Date:** 2026-12-02

## Context
Antigravity's FAQ permits running the unmodified harness through its supported interfaces. That covers headless mode, and calling it as a tool or subagent from another harness. The FAQ forbids:
- using its entitlements or OAuth tokens inside third-party software;
- turning it into a raw model proxy;
- pooling entitlements across users.

In February 2026, Google suspended Antigravity access for many accounts that routed its OAuth through third-party tools. In forum replies, an orchestrator that cycles several accounts to get around quota was called a violation that risks suspension. Sources are in docs/RESEARCH.md.

## Decision
- Chargehand runs only the unmodified `agy` binary, through its documented headless flags.
- It never opens, copies or forwards anything in agy's state directory. It only bind-mounts that directory in place for the sandbox.
- It never calls Google endpoints itself.
- It has no support for several accounts or switching between them, in code, config or docs.
- Capacity beyond one free account comes from Google AI Pro or Ultra, or from a Gemini API key (`auth = "api_key"`).
- Concurrency defaults to 2. Quota errors start a cooldown instead of retrying at once.

## Consequences
- Throughput is capped by one account's quota. Waiting is the answer to quota errors.
- The compliance argument is short and can be checked: "the official binary, used as documented, by its owner".
- Revisit if Google changes the FAQ, publishes an orchestration policy for consumer plans, or offers an official SDK route.
