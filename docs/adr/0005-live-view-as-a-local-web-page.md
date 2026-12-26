# 0005: A live 2.5D view as a local web page, beside the terminal view

- **Status:** accepted (the human asked for it to be built on 2026-12-16)
- **Date:** 2026-12-16

## Context
On 2026-12-13 the human chose a live terminal view, `status --watch` in Phase 8, and no web dashboard (ADR 0004, PROGRESS session 7). SPEC §3.3 lists "A web UI" as a non-goal.

On 2026-12-16 the human asked for more: to watch the lead and every agent in an interactive 2.5D view. That means an isometric board with the lead as a desk, the workers as stations, and animations for state changes. A terminal can't draw that well, so this reverses the "no web dashboard" part of the earlier choice.

What still holds:
- runtime code is standard library only, and any dependency needs the human's approval;
- Chargehand never touches the user's checkout and never calls a provider's endpoints;
- logs and output never show secrets;
- the lead and the CLI are the only things that change state.

## Decision
- **`chargehand ui`** serves a local page on `127.0.0.1` only, from `http.server`, with no option to bind any other address. A random token in the printed URL guards every data route, together with `Host` and `Origin` checks and a strict Content-Security-Policy (docs/UI-PLAN.md §3).
- **Read-only:** the page and its server never write state, take the state-root lock, mark runs lost, run git or start agents. A new module, `view.py`, builds a snapshot from the state root and the config. Both the page and `status --watch` use it.
- **What the lead is doing:** the CLI appends each lead command to `<state root>/lead.ndjson`, with no arguments' text. The page derives the lead's state from it, and labels inferred states as inferred.
- **Private by default:** no briefs, notes, feedback, review notes, logs or worker output text, no absolute paths and no process ids. `--show-output` and `--show-prompts` opt in, through a redactor.
- **No build step:** the front end is static HTML, CSS and ES modules in the package, drawn in SVG, with one canvas for what moves (amended 2026-12-26, docs/UI-PLAN.md §5.10). No npm, bundler, framework, external font or CDN.
- **Terminal view stays:** `status --watch` remains the SSH and plain-text view. The page also has its own text view, and a page that needs no JavaScript.
- **Later amendment:** the page writes three small files of its own in the state root, never a run: a note for the lead (UI-PLAN §5.6), a model pick for an agent's next runs (§5.8), and the cached list of agy's models, by running `agy models` through `proc` (§5.8). Each route takes JSON only, with the token and a same-origin `Origin`. The page still never accepts, cancels or dispatches. Its terminal (§5.9) only reads.
- **Phase:** Phase 8 adds `view.py` and `lead.ndjson`. The page is a phase of its own after Phase 8 (docs/UI-PLAN.md §7).

## Consequences
- SPEC §3.3 drops the web UI from its non-goals. A new feature, F13, gets acceptance criteria. §4.3 gains `lead.ndjson`.
- Chargehand gains a network listener, even if loopback only. The token, `Host` check and CSP are tested acceptance criteria, not just conventions.
- Other local users on the machine can reach the port, but not the data without the token. Anything on the machine that runs as the same user could already read the state root.
- The JavaScript has no tests or linter of its own unless the human approves a dev tool. Its logic stays small, and the snapshot is tested in Python.
- Revisit this ADR if:
  - the page needs buttons that act (accept, cancel, dispatch), which would put a write path behind a web port;
  - the page needs to be reachable from another machine;
  - the board needs a rendering library or a build step.
