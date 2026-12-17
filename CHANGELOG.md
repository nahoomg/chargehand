# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- Specification, phase plan, decision records and the Claude Code plugin files.
- Package scaffold with `chargehand --version`, ruff and pytest tooling, and CI.
- Findings from the Phase 0 spike of `agy` as a headless worker (docs/SPIKE.md).
- `chargehand ui`: a live 2.5D office view of the lead and its agents, served on 127.0.0.1 with no build step, plus `scripts/ui_demo.py` to see it without any agent.
- The live view shows what the lead's Claude Code session is doing, such as "Running make
  check" or the task in progress, from the plugin's hooks (docs/UI-PLAN.md §2.4).
- `chargehand notes`: notes left for the lead from the live view, which the plugin's notes hook hands to Claude.
- `chargehand models` and `chargehand pick`: choose each agent's model and thinking level for its next runs, from the CLI or an agent's popup in the live view. agy's models come from `agy models`.
- The live view's run panel shows the worker's terminal: its commands, files and steps as they happen, with ANSI colours, and with `--show-output` the output and the agent's words. Clicking a run's desk opens it.
