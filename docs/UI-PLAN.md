# Chargehand: live 2.5D view, design plan

- **Status:** built on 2026-12-16, at the human's request, ahead of Phase 8 (SPEC F13). Differences from the draft below:
  - `view.py` uses `supervise.is_alive`, a read of `/proc`, for the "supervisor gone" flag. It still calls nothing that writes or kills.
  - With no `CHARGEHAND_LEAD`, the lead's name is `claude` inside Claude Code (`CLAUDECODE=1`) and `human` elsewhere, so the plugin needed no change.
  - `cli` logs most commands after they run, so `dispatch` logs the ticket but not the new run id.
  - `/text` also takes the token as `?t=`, since a page with no JavaScript can't trade it for a cookie.
  - `scripts/ui_demo.py` simulates a feature on four agents, to watch the board without spending quota.
  - Open questions 1 to 6 took the recommended answers, except that the page went in now rather than in its own later phase.
- **Date:** 2026-12-16
- **Decision record:** ADR 0005 (proposed).

## 1. Goal

`chargehand ui` serves a local page that shows a feature's work live, as an isometric board:
- **The lead.** Claude Code, or the autopilot after Phase 8, drawn as a desk. It shows what the lead is doing now: planning, dispatching, waiting, reviewing, accepting or rejecting.
- **Each worker.** One station per run slot of each agent (`agy` today; `codex`, `claude`, `gemini` and `command` after Phase 6). Each busy station shows its ticket, run state, elapsed time, last output line, gate results and review verdict.
- **Capacity.** How many runs are active, the free slots per agent and overall, each account's cooldown, and today's usage.

The page only watches. It never writes state, never calls an agent and never runs git.

## 2. Where the data comes from

### 2.1 Read-only, from the state root

A new module, `view.py`, builds one snapshot from what is already on disk (SPEC §4.3, with Phase 6's changes):

| Shown | Source |
|---|---|
| Runs: id, ticket, agent, attempt, state, reason, timestamps, gates, review verdict, summary | `runs/*/run.json` |
| Gate results, one light per gate | `runs/*/gates.json` (names and pass, warn or fail only, no evidence) |
| Review verdict and reviewer | `runs/*/review.json` (verdict only, no notes) |
| Last output line and its time | the tail (last 8 KiB) of `runs/*/events.ndjson`, see §4.2 |
| Stall progress | the mtimes of `events.ndjson` and `stderr.log` against the agent's `stall_timeout` |
| Elapsed time against the hard timeout | `started_at` and the agent's `hard_timeout` |
| Cooldowns | `cooldown.json`, per account after Phase 6 |
| Tickets: ready, blocked, review, done | `tickets.py`, given the run summaries and `done.json` |
| Agents, slots, timeouts | `chargehand.toml` through `config.py` |
| Usage today, per agent | `usage.py` over the run records |
| Lead activity | the new `lead.ndjson`, §2.3 |

The shape follows `status --json` (SPEC §4.6) and extends it. The snapshot is versioned (`"schema": 1`), so the terminal view and the page can share it (§7).

### 2.2 Why not call `status --json` as is

`status` isn't read-only. It marks runs whose supervisor is gone as `supervisor_lost`, and kills what is left of their worker's group (AC3.7). The page must not do that. `view.py` runs the same liveness check without acting on it, and shows such a run as "supervisor gone, not yet marked". The lead's next `status`, `wait` or `dispatch` marks it, as today.

For the same reason, `view.py` never takes the state-root `lock`. It doesn't need it: every state file is written atomically by rename (SPEC §4.5), so a read sees either the old file or the new one. A file that is missing or doesn't parse mid-read is skipped for that tick.

`view.py` imports `paths`, `config`, `state` (read functions only), `tickets` and `usage`. It doesn't import `runs`, `supervise`, `gitx` or `proc`. A test checks those imports, as for the other boundaries in CLAUDE.md.

### 2.3 What the lead is doing

Nothing on disk says what the lead is doing today. The plan adds one small append-only activity log, written by the CLI, never by the page.

`<state root>/lead.ndjson` gets one line per lead command:

```json
{"at": "2027-01-20T09:12:03Z", "lead": "claude", "cmd": "dispatch", "run": "calc-01-a1", "ticket": "calc/01"}
```

- `cli` appends a line when one of these starts: `tickets`, `frontier`, `dispatch`, `wait`, `show`, `review`, `accept`, `reject`, `cancel` or `mark-done`. `wait` also appends one when it returns. A line holds the command, the `show` view, the run and the ticket, never note or feedback text.
- `lead` comes from `CHARGEHAND_LEAD`. The plugin sets `claude`, Phase 8's autopilot writes `autopilot`, and other leads may set their own name. A name outside `[a-z][a-z0-9-]*` becomes `other`, and no variable means `human`.
- The log is capped. Once it passes 1 MiB, the next writer renames it to `lead.ndjson.1`, replacing the old one.

The page derives the lead's state from the newest lines:

| Lead state | Rule |
|---|---|
| `dispatching` | the last command is `dispatch`, less than 10 s ago |
| `waiting` | a `wait` started and hasn't returned |
| `reviewing <run>` | the last command is `show --diff`, `--review`, `--gates` or `--result` on a run in `review` |
| `accepting <run>`, `rejecting <run>` | the last command is `accept` or `reject`, until the run's state changes |
| `planning` | the last command is `tickets` or `frontier`, or no command for 30 s while tickets are ready and no `wait` is open |
| `idle` | nothing ready, nothing active and nothing in review |

"Planning" is a guess, since Chargehand can't see the lead think. The lead's tooltip says "inferred".

### 2.4 What the lead's session is doing

The state above comes from Chargehand's own commands, so between them the page could only guess. The plugin's hooks fill that gap. On each of these Claude Code events, `hooks/activity.py` hands the hook's JSON to `chargehand activity`, which appends an `activity` line with a short phrase:

| Event | Phrase |
|---|---|
| `UserPromptSubmit` | "Thinking…" |
| `PostToolUse` on `TodoWrite` | the in-progress task's `activeForm`, such as "Building the parser" |
| `PreToolUse` on other tools | the tool and a safe target: "Editing scene.js", "Reading SPEC.md", "Running make check", "Searching the code" |
| `Stop` | "Waiting for you" |

The bubble above the lead, the lead's card, its detail panel and the text page show the newest phrase while it is less than 2 minutes old, and the state's own words after that. The state still decides where the lead walks, and the detail panel shows both (AC13.12).

- **What Claude Code shows next to its spinner.** When a task is in progress, its `activeForm` is exactly the text Claude Code shows there, so the page shows the same. Otherwise Claude Code shows a random verb, such as "Pondering", which no hook receives. The page shows the hook's phrase for what Claude is actually doing instead.
- **Privacy.** A phrase never holds a prompt, a file's content, a tool's output or a whole command: only a task's title, a tool's name, a file's base name and a command's first word, or first two for programs like `make` and `git`. It is one line of at most 60 characters, and anything that looks like a key or a token is masked as `•••`.
- **Speed.** The hook starts `chargehand activity` in the background and returns at once, prints nothing and always exits 0. It has no `onFailure` setting, so a failure never blocks a tool call. Without `chargehand` on PATH it does nothing.

## 3. How it is served

### 3.1 Command

`chargehand ui [--port N] [--no-open] [--show-output] [--show-prompts]`

- It binds `127.0.0.1` only. There's no `--host` option, and a test checks the bound address.
- The port is 0 by default, so the OS picks a free one.
- It prints one line to stdout, the URL with a random token: `http://127.0.0.1:43817/#t=<32 hex>`. The token sits in the fragment, so it never reaches a server log or a `Referer`. Diagnostics go to stderr.
- It opens the URL with `webbrowser.open` unless `--no-open`. If the boundary rules call for it, that goes through `proc`.
- It runs until Ctrl-C, SIGTERM or SIGHUP, then shuts the server down and exits 0. It starts no other child process.

### 3.2 Server (standard library only)

- `http.server.ThreadingHTTPServer` with a small handler, in a new module `ui.py`, which doesn't import `cli`. `cli` parses the options, prints the URL and maps errors to exit codes.
- Routes:
  - `GET /` and a fixed allowlist of static files (`ui.STATIC`): the page, its stylesheet, its icon and its ES modules. Anything else is 404. Names are looked up, never joined into paths, so there's no traversal.
  - `POST /api/session` trades the token for an `HttpOnly`, `SameSite=Strict` cookie, because `EventSource` can't send headers.
  - `GET /api/snapshot`: the current snapshot as JSON.
  - `GET /api/stream`: Server-Sent Events. The server polls the state root every 500 ms, re-reads only the files whose mtime or size changed, and sends a full snapshot when anything changed, plus a heartbeat every 15 s. The client keeps the last snapshot and diffs it to drive the animations.
  - `GET /text`: the text fallback (§5.4).
- Every other method gets 405.
- Each request is checked:
  - `Host` must be `127.0.0.1:<port>` or `localhost:<port>`, against DNS rebinding;
  - `Origin`, when present, must match;
  - every route except the static files needs the token or the cookie;
  - responses carry `Content-Security-Policy: default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer` and `Cache-Control: no-store`.
- At most 8 stream clients. A ninth gets 503.

### 3.3 Front end: static files, no build step

It can ship that way. The files live in `src/chargehand/ui_static/` as package data, read with `importlib.resources`:
- plain HTML, CSS and JavaScript ES modules, which current browsers load directly. No npm, bundler or transpiler;
- no external fonts, scripts or images (the CSP forbids them anyway), and the system font stack only;
- the room, the furniture and the labels are **SVG**, which gives hit-testing, `aria-label`s and crisp zoom for free, and is redrawn only when it changes. Everything that moves is drawn on **one canvas** over it (§5.10). Three.js or another engine would be a dependency, vendored or fetched, and 2.5D doesn't need one.

No dependency is needed, runtime or dev. The page's modules, each with one job:

| File | What it does |
| --- | --- |
| `index.html` | The page's frame: header, rail, board, side panel and dialogs. |
| `app.js` | Connects to the stream, diffs each snapshot into events, and drives the rail, lists, popups and keys. |
| `scene.js` | The office: lays out the floor, draws the rooms, desks, furniture and labels as SVG, decides where everyone goes, and owns the camera. |
| `stage.js` | The canvas: when to draw a frame, who hides behind what, the effects and particles, and the cat. |
| `crew.js` | The creatures: one design per agent kind, and the puppet that poses and moves them. |
| `vocab.js` | What each run state and lead state is called, and the pose, mood and icon it shows. |
| `svg.js` | SVG and colour helpers, the isometric projection, and the theme's palette. |
| `icons.js` | Icon paths, agent kinds and their avatars. |
| `style.css` | Theme, layout, and the page's own small transitions; motion turns off with M or `prefers-reduced-motion`. |

A test checks that every module a script imports is in the server's allowlist.

`make check` keeps working, since ruff covers the Python and the docs. JavaScript gets no linter unless the human approves one (open question 5).

## 4. Security

### 4.1 By default, no secrets and no prompts

The snapshot holds only what §2.1's table lists, and never:
- the contents of `brief.md`, `note.md`, `feedback.md`, `review-notes.md`, `schema.json`, gate logs, `stderr.log` or `supervisor.log`;
- process ids, process group ids or `clone-config`;
- environment variables. None are on disk today, and the snapshot builder reads none.

`--show-prompts` adds a "Brief" tab per run, with `brief.md` and `note.md` passed through the redactor (§4.3). The page then shows a "prompts visible" banner for as long as it's open.

### 4.2 The last output line

A worker's output is model text. It may quote secrets from the repo or carry a prompt injection. By default a station shows only the event's kind and its step or tool name, for example `step_update · edit_file`, never free text. `--show-output` adds the text, after the redactor, cut to 160 characters, and always inserted as `textContent`, never as HTML.

### 4.3 Redactor

It applies to every string from a run that reaches the page: `detail`, `worker_summary`, the output line, and the brief with `--show-prompts`.
- The absolute state root becomes `<state>`, the repo's absolute path becomes `<repo>`, and the home directory becomes `~`. The user name never appears.
- Known secret shapes are masked: `sk-…` and `sk-ant-…`, `AIza…`, `ghp_…`, `gho_…` and `github_pat_…`, `xox?-…`, AWS key ids, PEM blocks, and `NAME=value` where the name ends in `KEY`, `TOKEN`, `SECRET` or `PASSWORD`.
- Control characters are stripped.

The redactor is a second line of defence, not a guarantee. The first is sending no free text unless the human opts in.

### 4.4 Paths and names

- The header shows the repo directory's name only: not its path, the state root or its `<repo-key>`.
- `ticket_path` is already repo-relative and stays.
- Agent names and kinds are shown. Account identifiers, such as the email of a provider's login, are never read (ADR 0001, ADR 0004).

### 4.5 Read-only by construction

- `view.py` opens files read-only and has no write call. A test hashes the whole state root before and after hitting every route, and requires it unchanged.
- `ui.py` writes only through its three POST routes: a note (§5.6), a pick (§5.8), and the cached model list (§5.8). Each is a small file of its own in the state root; none touches a run. The token lives in memory only.

## 5. The 2.5D scene

### 5.1 Layout

An isometric floor of 2:1 diamond tiles, seen from the south-east:

```text
                    ┌──────────────┐
   backlog shelf    │  LEAD  DESK  │      integration tower
   (ready tickets)  └──────────────┘      (one block per merge)
          │                │                      ▲
          ▼                ▼                      │
   ┌─ agy bay ────────┐ ┌─ codex bay ──────┐  conveyor
   │ [pad] [pad]      │ │ [pad]            │ ─────┘
   └──────────────────┘ └──────────────────┘
   ┌─ claude bay ─────┐ ┌─ gemini bay ─────┐
   │ [pad]            │ │ [pad] [pad]      │
   └──────────────────┘ └──────────────────┘
```

- **Lead desk**, at the back in the centre. A figure sits at it, with a tag for its state (§2.3): a clipboard for planning, a card in hand for dispatching, an hourglass for waiting, a magnifier over a card for reviewing, a green stamp for accepting and a red one for rejecting.
- **Agent bays**, one per configured agent, in config order. A bay has one pad per `max_parallel` slot. An empty pad is dim, and a busy one holds a station. The bay's sign shows the agent's name, its kind's icon and its load, such as "2/3 busy".
- **Station** (a run), a small machine on a pad, showing:
  - the ticket id on its front, with the title on hover;
  - a colour and icon for its state: preparing (grey, spinner), running (blue, pulsing), gating (amber, lights filling) or review (violet, card raised);
  - a ring for the time elapsed against `hard_timeout`, and a thinner ring for the time since the last event against `stall_timeout`, which turns orange past half;
  - a gate pole with one light per gate: green, amber for a warning, red, or off when it hasn't run;
  - a ticker strip with the last output line (§4.2);
  - after review, a badge with the verdict.
- **Backlog shelf**, on the left: ready tickets as cards, blocked ones greyed with a chain, exhausted ones crossed out.
- **Integration tower**, on the right: one block per integrated run, labelled with its ticket, with `crew/integration/<feature>` on the plinth.
- **HUD**, across the top:
  - active runs and free slots overall;
  - a bar per agent for today's tokens, with the cost if `[pricing]` is set;
  - a chip per account in cooldown, with a countdown;
  - the snapshot's age, which turns red when the stream has been silent for 30 s.

### 5.2 Animations for state changes

The client diffs each new snapshot against the last one and plays what changed:

| Change | Animation |
|---|---|
| a new run (dispatch) | the lead throws the ticket as a paper plane, which loops on its way from the shelf past the lead's desk to a pad, where the station rises and the worker looks up with a "!" |
| `preparing` to `running` | sparks at the desk, and the worker starts |
| a new output event | the label's step changes, and the worker acts it out: typing, reading a book, searching with a magnifier, launching a command, or pondering |
| `running` to `gating` | a sheet of light sweeps over the desk while the gate lights fill as `gates.json` reports them |
| `gating` to `review` | the worker throws its result to the lead as a violet plane |
| a review recorded | the verdict badge shows on the station, and an approved worker gets a "✓" |
| `integrated` | confetti, the worker cheers and everyone idle claps, then a drone carries the crate to the pallet, which gains it when it lands |
| `changes_requested`, `conflict` | a crumpled ball bounces from the lead by the worker to the shelf, and the worker facepalms |
| `failed` | a puff of smoke, then a small storm cloud stays over the worker |
| `canceled` | a puff of smoke |
| a cooldown starts | the agent walks to the lounge and sleeps on a beanbag in a nightcap, with the time it's back |

Finished stations stay on their pad, faded, for 60 s, then clear. A toggle keeps them.

`prefers-reduced-motion` turns every movement into an instant change of colour and badge. A "Motion" toggle in the HUD does the same.

### 5.3 Interaction

- Hovering a station, bay, card or the desk shows a tooltip.
- Clicking a station opens a side panel: run id, ticket and title, agent, attempt, the state's timestamps, each gate's result, the review verdict and reviewer, the summary, and with `--show-prompts` the brief.
- Drag to pan, scroll or press `+` and `-` to zoom, and press `R` to turn the board a quarter turn.
- A filter picks the feature when the state root holds runs of more than one.
- The page has no button that dispatches, accepts, rejects or cancels. The side panel shows the CLI command the lead would run, for copying.

### 5.4 Text fallback

Three levels, all from the same snapshot:
- **In the page:** a "Text" toggle, or `?view=text`, swaps the board for a table of agents, runs and tickets, updated by the same stream. In both views, a visually hidden `aria-live` region announces each change, for example "calc/02 on codex: gating to review".
- **Without JavaScript:** `/text` serves the table as plain server-rendered HTML, with `<meta http-equiv="refresh" content="2">`. It needs the session cookie, so the page links to it once the session is set.
- **In the terminal:** Phase 8's `status --watch` stays, on the same snapshot (§7). It works over SSH, where the page doesn't.

### 5.5 People and pace

Each kind of agent is its own creature, drawn for Chargehand: agy is Zip, an astronaut that hovers; codex is Tock, a walking terminal; claude is Ember, with a mane of rays (and a cape when it leads); gemini is a pair of twins; cursor is a paper fox; and so on through `crew.js`, which names each one. The same drawings are the agents' portraits in the rail and popups. They blink, breathe, look at the pointer, and now and then fidget each in their own way. An office cat naps and wanders, and purrs when clicked.
- Each desk has a laptop. A run's worker sits at it and types while the run runs; the open lid's back shows the ticket in the run's state colour. A free desk's laptop is shut.
- While its gates run, it waits for review, or it's merged, a worker leans back, and now and then gets up for a coffee at the machine. An agent with no run sits at a free desk and does the same.
- An agent on a quota cooldown walks to the lounge and recharges on a beanbag, in a nightcap, under a chip with the time it's back.
- The lead walks to a run it reviews, but only once that worker is at its desk, and the worker skips its coffee meanwhile. It also walks over briefly to hand a ticket to a worker it dispatches. Otherwise, waiting included, it stays at its desk.

How people move:
- Every walk follows the lanes: out of a room through its door, along the lane in front of the pods, across rows by the nearest aisle, and in through the next door. Each route point is tagged as leading out of a room, along a lane, or into one, so a goal that changes mid-walk leads back out the way the figure came, never through a desk or a glass wall.
- Walks ease in and out at about 1.6 tiles a second, and the stride follows the distance walked, so feet don't slide.
- Two or more at the coffee machine chat in turns.

Text on the board changes calmly: a worker's latest step stays up at least 4 s and the lead's bubble 6 s. The bubble is one element that keeps its place and width; it is redrawn, with a short pop, only when its words change. The demo script runs at the same pace.

### 5.6 Your office: notes for the lead

The human's office sits beside the lead's. Clicking it (or N) opens a note pad: the note goes to `POST /api/notes`, the one route that writes (AC13.10), and lands in a tray on the desk. When the lead takes it (`chargehand notes --take`, which the plugin's notes hook runs at Claude's next step), the lead gets up, walks over, picks the note up, carries it back and reads it, and the bubble says so. A note is the human's message to the lead: it's never put in a worker's brief.

The route accepts only JSON with the token or cookie and a same-origin `Origin`, so a page on another site can't post one. Notes are their own files, so writing one takes no lock and leaves runs alone.

### 5.8 Models and thinking levels

Each agent's popup has a **Model** section, so the human can choose what the agent's next runs use without editing `chargehand.toml`, which only the human edits and the lead may not touch:

- **agy** lists its models with `agy models`, the unmodified binary run through `proc` with the worker's environment. The answer is cached in `<state root>/models.json` (`chargehand models --refresh`, or "Refresh the list" in the popup), so the view never waits on it. A model whose id ends in a level, such as `gemini-4-hydrogen-high`, shows as the model "Gemini 4 Hydrogen" with "High" as its **Thinking** choice. Picking a thinking level picks that id, and an effort can't be added on top of one. Only the models the account lists can be picked. agy 1.5.30 lists only the models the signed-in account may use, so an account allowed only Hydrogen sees only Hydrogen; if a later agy marks some as unavailable, `parse_list` is where to read that mark.
- **Other kinds** have no list command that runs without a prompt, so the human types a model name, with the names their CLIs document as suggestions (`sonnet`, `opus`, `haiku` for claude). Codex also offers its reasoning efforts (`minimal` to `xhigh`).
- A **pick** lives in `<state root>/picks.json`, written by `POST /api/picks` or `chargehand pick <agent> --model M --effort E`, and cleared with "Use chargehand.toml's" or `pick --clear`. Dispatch applies it to runs started after it; running runs keep theirs. Each run records the model and effort it ran with in `run.json`, and the supervisor passes those to the adapter. A pick that the agent no longer offers, after a config change or a new list, is ignored, and the config wins.
- `chargehand models` prints each agent's configured model, its pick and what it offers (`--json` too).

Each run's row, its panel and the agent's popup show the model and effort the run used, shortened on rows (`hydrogen-high · low`).

Why not write `chargehand.toml` from the page: it is the human's file, the guard keeps the lead out of it, and a web route that rewrote it would put the whole config (binaries, sandbox, env) behind a port. A pick changes only a model and an effort, checked against what the agent offers.

Like a note, a pick is a small file of its own: writing one takes no lock and leaves runs alone (AC13.13).

### 5.9 The worker's terminal

Each run's panel has a **Terminal**: a dark box, opened by clicking the laptop on the run's desk, which scrolls the panel straight to it, that shows what the worker did, the way its terminal would have:

- `$ flutter test` for a command, `read lib/main.dart` for a file it read, wrote or edited (relative to its clone), the tool's name for any other tool, and `✓ run_command 3.2s` when a step ends.
- ANSI colours, such as a test runner's green and red, come as `[colour, text]` spans that the page draws as text nodes, never as HTML. Other escape sequences are dropped. A line keeps its colours only if redacting each span gives the same text as redacting the whole line, so a key split by a colour code is still masked.
- With `ui --show-output`, also the command's output (at most 40 lines a step), the agent's own words, joined from the pieces agy streams into whole lines, and the worker's stderr. Without it, the box shows the steps only and says how to see the rest.

`GET /api/terminal/<run>?events=N&stderr=M` returns the lines after those byte offsets of `events.ndjson` and `stderr.log`, and the offsets to ask from next. `terminal.py` reads whole lines only, at most 256 KiB a request, and passes every line through the redactor. The page asks once a second while the run is active and once for a finished run, keeps one terminal per run so a new snapshot never starts it over, follows the end unless the human scrolls up, and can grow to fill the room. It polls rather than riding the SSE stream: the stream carries one snapshot for every open page, while terminal output is large and wanted for one run at a time, so only an open panel asks for it, and from where it left off. The brief and prompts never appear: the terminal skips the user's turn in every event stream. It reads agy's, codex's, claude's and gemini's stream events, and a command agent's plain output (AC13.14).

### 5.10 Keeping it light

The view is meant to stay open all day beside real work, so what it costs is part of its design. An SVG or CSS animation makes the browser repaint the board at the screen's full rate for as long as it runs, however small it is. So:
- Everything that moves is on one canvas, cropped to the room, over an SVG that is redrawn only when its inputs change. Labels are keyed, and only one whose words changed is redrawn.
- The stage draws at 30 frames a second while someone walks or an effect plays, 20 while someone works, and 10 while everyone rests. It waits out the gaps on a timer. If a frame takes over 7 ms to draw, the rates halve.
- With the page hidden, the board off screen or motion off, no frames run. With motion off, each change draws one still frame.
- Furniture stays in the SVG below the canvas. Its outline is cut out of whoever stands behind it, so nothing is drawn twice.
- No style animates without end, except in steps (AC13.15).

Total CPU of a headless Chromium with software rendering, the worst case, on the same five-run board (100% is one core, measured 2026-12-26):

| Board | Before | After |
|---|---|---|
| busy, runs changing state | 179% | 46% |
| five runs, no changes | 155% | 39% |
| no runs | 121% | 26% |
| page hidden | not measured | 0.2% |

## 6. Snapshot shape (schema 1)

```json
{
  "schema": 1,
  "at": "2027-01-20T09:20:00Z",
  "repo": "calc-demo",
  "features": ["calc"],
  "lead": {
    "name": "claude",
    "state": "reviewing",
    "run": "calc-01-a1",
    "since": "2027-01-20T09:19:40Z",
    "inferred": false
  },
  "capacity": {"active": 2, "slots_free": 1, "max_parallel": 3},
  "agents": [
    {
      "name": "agy",
      "kind": "agy",
      "product": "agy",
      "max_parallel": 2,
      "busy": 1,
      "account": "agy",
      "cooldown_until": null,
      "usage_today": {"total_tokens": 41230, "cost": null}
    }
  ],
  "runs": [
    {
      "run": "calc-01-a1",
      "ticket": "calc/01",
      "title": "Add sub()",
      "agent": "agy",
      "attempt": 1,
      "state": "review",
      "reason": null,
      "detail": null,
      "created_at": "2027-01-20T09:12:03Z",
      "started_at": "2027-01-20T09:12:05Z",
      "ended_at": "2027-01-20T09:19:30Z",
      "hard_timeout_s": 2700,
      "stall_timeout_s": 900,
      "last_event_at": "2027-01-20T09:19:28Z",
      "last_line": {"kind": "result", "step": null, "text": null},
      "gates": {"overall": "pass", "each": {"scope": "pass", "secrets": "pass", "verify": "pass"}},
      "review": {"verdict": "approve", "reviewer": "claude"},
      "summary": "Added sub() with two tests",
      "supervisor": "alive"
    }
  ],
  "tickets": [{"ticket": "calc/03", "title": "Add div()", "state": "blocked", "attempts": 0}],
  "integration": {"branch": "crew/integration/calc", "merged": ["calc/00"]},
  "options": {"show_output": false, "show_prompts": false}
}
```

`product` is the agent's kind, or for a command agent the known product its program is (cursor, grok, aider, opencode, copilot and others), else `command`; the program's path isn't sent. The page shows only agents in use (the default, busy, cooling down or with runs). `last_line.text` is `null` unless `--show-output`. Gate names are whatever `gates.json` records, so Phase 7's cross-review fits in later.

## 7. Where it fits

- **Phase 8**, as planned, builds `status --watch`. This plan asks Phase 8 to build it on `view.py`'s snapshot and to add `lead.ndjson`, since both views need them. That's two more commits in Phase 8:
  1. `feat(view): build a read-only snapshot of the state root`
  2. `feat(cli): log lead commands to lead.ndjson`
- **The page itself** gets a phase of its own after Phase 8, so that Phase 8 still fits one session (CLAUDE.md, Pro limits). The recommendation is to insert it as **Phase 9: live 2.5D view**, and renumber "ready for other developers" to Phase 10, so the page ships before v1.0.0 and its README (open question 1).
- SPEC changes, in that phase's first commit:
  - §3.3 drops "A web UI" from the non-goals and points to ADR 0005;
  - a new feature F13 with its acceptance criteria (§7.1);
  - §4.1 gains `ui`, §4.3 gains `lead.ndjson`, and §5 gains `view.py`, `ui.py` and `ui_static/`.

### 7.1 Draft acceptance criteria (F13)

- **AC13.1** `ui` binds 127.0.0.1 only, and prints one line, the URL, to stdout.
- **AC13.2** A request with a wrong `Host` or `Origin`, or without the token or cookie, gets 403. Methods other than `GET`, apart from `POST /api/session`, get 405. Paths outside the allowlist get 404.
- **AC13.3** Serving every route leaves the state root byte for byte unchanged, and marks no run lost.
- **AC13.4** By default the snapshot holds no brief, note, feedback, review notes, log text or output text, no absolute path, and no process id.
- **AC13.5** The redactor masks §4.3's secret shapes and §4.4's paths, including with `--show-output` and `--show-prompts`.
- **AC13.6** The stream sends a new snapshot within 1.5 s of a run's state change.
- **AC13.7** The lead's state follows §2.3's rules.
- **AC13.8** Ctrl-C, SIGTERM or SIGHUP stops the server and every stream thread within 2 s, and `ui` exits 0.
- **AC13.9** `/text` shows the same runs as the snapshot, with no JavaScript.

### 7.2 Tests

- Python, with `tests/support.py` repos and the fakes: at least one test per AC, named after it, for example `test_ac13_3_ui_writes_nothing`. The server runs in a thread on port 0, and `no_orphans` checks that nothing is left behind.
- An end-to-end test drives SPEC §12.1's fake flow while recording the stream, and checks that each ticket goes `preparing`, `running`, `gating`, `review`, `integrated`.
- The JavaScript has no test runner, since that would be a dependency. Its logic stays small: §5.2's table is data, and the snapshot is tested on the Python side. The phase verifies the page by hand in the browser pane, on the toy repo with fakes, with screenshots in the PR.

### 7.3 Planned commits (the UI phase)

1. `docs(spec): add the live 2.5D view`
2. `feat(ui): serve the snapshot on 127.0.0.1 with a token`
3. `feat(ui): draw the isometric board with no build step`
4. `feat(ui): animate state changes and add the text view`
5. `docs: show the live view in the README`

## 8. Risks

- **The lead's activity is partly inferred.** Claude Code may think for minutes without a command. The page marks "planning" as inferred rather than claiming to know.
- **Polling cost:** a few `stat` calls per run every 500 ms. With 50 runs kept, that's a few hundred system calls a second at most, and `clean --purge` keeps the count down.
- **Browsers:** ES modules, SVG and `EventSource` work in every current browser. Old ones aren't supported.
- **Scope creep:** buttons that act, such as accept or cancel, are tempting. They stay out, because the page is a view, and the lead or the human acts through the CLI. Adding actions would put a write path behind a local web port, and needs a new ADR.
- **SSH:** the page needs a local browser. Over SSH, use `status --watch`, or forward the port by hand with `ssh -L`, which keeps the token check.

## 9. Open questions for the human

1. **Phase:** insert the page as Phase 9, before the release phase (recommended), or add it after the release as Phase 10?
2. **Lead activity:** add `lead.ndjson`, written by the CLI (recommended), or show only what the run files imply, which leaves only reviewing, accepting and rejecting?
3. **Output text:** keep the last output line's text off unless `--show-output` (recommended), or show it by default after the redactor?
4. **`status --watch`:** keep it as the SSH and text view, on the same snapshot (recommended), or drop it?
5. **JavaScript linting:** none, so no dependency (recommended), or a dev-only tool such as Biome?
6. **Look:** flat-shaded geometric shapes drawn in SVG, with no assets (recommended), or sprite art, which someone would have to draw or license?
