# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed
- The guard hook blocks only real writes to `chargehand.toml`. A read such as
  `grep x chargehand.toml 2>/dev/null`, or a heredoc that mentions the file, was blocked.
- `chargehand show --diff` leaves lockfile patches out, so a long lockfile no longer
  pushes the code out of the view (AC8.5).

### Added
- Specification, phase plan, decision records and the Claude Code plugin files.
- Package scaffold with `chargehand --version`, ruff and pytest tooling, and CI.
- Findings from the Phase 0 spike of `agy` as a headless worker (docs/SPIKE.md).
