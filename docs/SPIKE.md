GO — agy 1.5.17, probed 2026-12-03. Both GO conditions hold. P6 was cut short and P7 not run because the account's weekly quota ran out. Phase 4 reran both on 2026-12-11 ("Phase 4 reruns" below).

# Spike: `agy` as a headless worker

## Verdict
- **Hang test:** P2 (stdin `/dev/null`) finished in 7.1 s and P3 (stdin on a pty) in 78.4 s, both inside the 180 s watchdog. 1.5.17 doesn't show the non-TTY hang of issue #318.
- **Commit test:** P4 (no sandbox, agy's own permissions) and P5 (bwrap with `--dangerously-skip-permissions`) both committed `test: hello`.
- **Caveats** that don't change the verdict but shape later phases:
  - The account's weekly quota ran out at P6 (resets around 2026-12-10). P6's `structured_output` and P7's skill lookup are unobserved; rerun them after the reset.
  - agy signs in through the OS keyring over the session D-Bus. In the SPEC §6.5 sandbox, that bus and other sockets in `/run/user/<uid>` stay reachable, which defeats much of the sandbox (P5b). Phase 4 has to fix this.
  - agy starts a background self-updater that escapes the worker's process group (P1).

## Environment
- Zorin OS 18.1 (Ubuntu 24.04 base), kernel 7.0.0-43-generic, x86_64
- git 2.43.0, Python 3.12.3, uv 0.13.9
- agy 1.5.17 at `~/.local/bin/agy`: one 278 MB Go binary, not a symlink. The newest release is 1.5.22.
- bubblewrap 0.9.0, with `kernel.apparmor_restrict_unprivileged_userns = 0`
- gitleaks: not installed
- One personal Google account signed in to agy. The Antigravity app ran on the same account during the spike.

## Method
- The harness is `spike/run.py`. Each probe ran in a fresh git repository under `/tmp`, never in this checkout.
- Every probe ran in its own process group under a watchdog: SIGTERM, then SIGKILL after 5 s. Processes left behind with a working directory inside the probe's directory were killed and reported.
- The environment was SPEC §6.4's worker environment: `HOME`, `USER`, `LOGNAME`, `TERM=dumb`, `NO_COLOR=1`, `GIT_TERMINAL_PROMPT=0`, `CHARGEHAND_RUN_ID`, and the set `env_allow` defaults (`PATH`, `LANG`). From P2 on it also had `AGY_CLI_DISABLE_AUTO_UPDATE=true` (see P1). No D-Bus variable was passed.
- P5 and P6 ran inside SPEC §6.5's prefix, with:
  - the existing §4.2 default paths;
  - agy's state dir bound read-write;
  - `<run>/schema.json` bound read-only.
- Raw output stays in `spike/out/`, which git ignores. In the excerpts below, `<redacted>` replaces conversation and error ids, `<run>` the temp directory, and `~` the home directory.
- Quota: 5 prompts sent (P2–P6), 4 answered, 53,211 tokens in total.

## Probes

### P1: version, help, models, install directories
Commands: `agy --version`, `agy --help` and `agy models`, with 30–60 s watchdogs.
- `agy --version` printed `1.5.17` on stdout (exit 0, 0.4 s).
- `readlink -f "$(command -v agy)"` printed `~/.local/bin/agy`, the path itself: a regular file of 278,438,600 bytes.
- `agy --help` printed 44 lines of Go's `Usage of agy:` on **stderr** (exit 0). Flags that matter beyond the documented headless ones:
  - `--settings`: "Settings for this session only, never saved", inline JSON or a file path;
  - `--mode`: `accept-edits`, `auto` or `plan`;
  - `--disable-slash-commands`: turns off slash commands and skill expansion in print mode;
  - `--add-dir` and `--log-file`;
  - `--print-timeout`, where the default `0s` waits for the turn to complete.
- `agy models` listed `gemini-4-hydrogen-{high,xhigh,medium,low}` (exit 0, 5.8 s), with `Fetching available models...` on stderr.
- **`agy models` started `agy --bg-updater --app_data_dir=antigravity-cli --gemini_dir=.gemini`.** It moved to its own session, outside the probe's process group, and kept running after agy exited. The harness found it by its working directory and killed it. The binary was not replaced: its timestamp is still 2026-11-25.

**Answer:**
- The only install directory to bind is `~/.local/bin`, which is already in §4.2's `ro_paths`.
- agy updates itself in a detached process unless `AGY_CLI_DISABLE_AUTO_UPDATE=true`, a setting documented on agy's troubleshooting page.
- The spike didn't test that variable. P2–P6 ran with it and left no process behind, but agy's 15-minute update debounce could explain that as well.

### P2: one prompt, stdin `/dev/null`
Command: `agy -p "Reply with the single word ok" --output-format json --print-timeout 2m`, with a 180 s watchdog.

Exit 0 in 7.1 s (agy's own `duration_seconds`: 2.8), stderr empty. The envelope:
```json
{
  "conversation_id": "<redacted>",
  "status": "SUCCESS",
  "response": "ok\n",
  "duration_seconds": 2.794179472,
  "num_turns": 1,
  "usage": {"input_tokens": 10645, "output_tokens": 14, "thinking_tokens": 12, "cache_read_tokens": 0, "total_tokens": 10659}
}
```
**Answer:** It finishes. The envelope keys and usage keys match SPEC §4.5 and the headless docs. Sign-in worked in the worker environment. Even a one-word prompt costs about 10.6k input tokens of agy's own context.

### P3: P2 with stdin on a pseudo-terminal
Exit 0, `SUCCESS`, `ok`. It took 78.4 s of wall time, and agy's own `duration_seconds` was 73.8, so the time was spent inside the turn. Nothing was written to the terminal.

**Answer:** It finishes. One sample can't show whether the pty or backend latency caused the slowdown. `/dev/null` did at least as well, so `stdin_mode = "devnull"` stays the default.

### P4: commit task, no sandbox, no skip-permissions
Command: `agy -p "Create hello.txt containing hi, then git add it and commit with message 'test: hello'" --output-format stream-json --print-timeout 4m`, with a 300 s watchdog.

Exit 0 in 43.4 s. Commit `test: hello` added `hello.txt`. stderr was empty. The stream had 1 `init`, 18 `step_update` and 1 `result` event, each keyed by `event`:
```text
{"event": "init", "init": {"cwd": ..., "permission_mode": "request-review", "tools": [60 names]}}
{"event": "step_update", "step_update": {"conversation_id", "step_index", "step_type", "state", "text_delta", "tool_name", "tool_info", "duration_seconds", "usage"}}
{"event": "result", "result": {the json envelope's keys}}
```
- `step_type` values seen: `user_input`, `agent_response` and `tool`, plus `error_message` in P6.
- `state` values seen: `ACTIVE` and `DONE`.

**Answer:**
- It committed. In print mode, agy's default permissions let it create a file, `git add` and `git commit` without approval.
- No soft-deny happened, so the exact stderr text is still unobserved. The headless docs say the notice names the tool and how to allow it.

### P5: P4 in the bwrap sandbox with `--dangerously-skip-permissions`
Exit 0 in 14.6 s. Commit `test: hello`. `init.permission_mode` was `always-proceed`, the result `SUCCESS`, and stderr was empty.

**Answer:** Sign-in works inside the sandbox, the network is reachable, and it committed. Sign-in works only because the sandbox still reaches the session bus (P5b).

### P5b (added): sign-in with `/run/user/<uid>` hidden
Command: `agy models` in P5's sandbox, plus `--tmpfs /run/user/1000`. No prompt.

Exit 1 in 1.2 s. stderr: `Error: Please sign in to view available models. Launch the CLI without arguments to sign in.`

**Answer:**
- agy reads its login from the OS keyring over the session D-Bus. Its install docs name the Linux Secret Service.
- It finds the bus at `/run/user/<uid>/bus` even without `DBUS_SESSION_BUS_ADDRESS`, so scrubbing the environment doesn't cut it off.

**Exposure.** Plain shell commands inside the §6.5 sandbox showed, without calling agy, that a worker can reach:
- the session bus;
- `systemd --user`: `systemctl --user is-system-running` answered over the bus, so `systemd-run --user` could start processes outside the sandbox;
- two SSH agent sockets, `keyring/ssh` and `gcr/ssh`, which held no keys at the time;
- the gpg-agent, keyring-control, audio and editor IPC sockets.

AC3.1 drops `SSH_AUTH_SOCK`, but the sockets stay reachable at well-known paths.

### P6: `--json-schema` inside the sandbox
Command: P5's task plus "Then reply with JSON that matches the provided schema.", with `--json-schema <run>/schema.json`.

Exit 3 in 6.8 s.
- agy read the schema through the read-only bind and echoed it unchanged in `json_schema`.
- The result: `status: "ERROR"`, `finished_reason: "error"`, all usage fields 0, and `error: "Individual quota reached. Please upgrade your subscription to increase your limits. Resets in 166h54m51s."`.
- The step types were `user_input` and `error_message`. stderr:
```text
error: Individual quota reached. Please upgrade your subscription to increase your limits. Resets in 166h54m51s.
AGY_ERROR: {"short_error":"RESOURCE_EXHAUSTED (code 429): Individual quota reached. Please upgrade your subscription to increase your limits. Resets in 166h54m51s.","status":"RESOURCE_EXHAUSTED","error_code":429,"code_kind":"http","retryable":true,"error_id":"<redacted>"}
```
**Answer: partly.**
- The schema path works inside the sandbox, so SPEC §6.5's schema bind is right.
- Whether `structured_output` is present and valid wasn't observed. The headless docs say `structured_output` holds the parsed object, `response` the same payload as text, and `json_schema` the enforced schema.
- This probe did record what a quota outcome looks like.
- Rerun it after the quota resets.

### P7: workspace skills in headless mode
Not run: the quota was exhausted.
- agy's help offers `--disable-slash-commands` to turn off "skill expansion in print mode", which suggests skills are expanded in print mode by default.
- Rerun it after the reset.

### P8: `--input-format stream-json`
Answered from `agy --help` and the headless docs. P2 and P3 didn't hang, so no live try was needed.
- **Input:** one NDJSON message per line on stdin, `{"event": "user", "message": {"content": "<prompt>"}}`.
- **Requirements:** it needs `--output-format stream-json`, and prompts given with `-p` are dropped.
- **Ending:** closing stdin ends the session after the current turn.
- **Errors:** invalid JSON or a missing `event` exits 1.

`prompt_via = "stream"` isn't needed.

### P9: API-key mode (skipped by decision)
From agy's docs:
- API-key mode needs `"modelProvider": "gemini"` in agy's settings, and `GEMINI_API_KEY` in the environment.
- The variable alone does nothing, and `GOOGLE_API_KEY` isn't read.

`agy --help`'s `--settings` could carry `{"modelProvider": "gemini"}` for one session without editing the user's settings. That's untested.

## Phase 4 reruns (2026-12-11)
agy 1.5.17, the same binary as in Phase 0: still the 278,438,600-byte file dated 2026-11-25. The human approved each command. Raw output is in `spike/out/p1b`, `p6b` and `p7`, which git ignores.

### P1b: the updater switch
Command: `agy models` through the harness, in the worker environment with `AGY_CLI_DISABLE_AUTO_UPDATE=true`, with a 60 s watchdog.
- Exit 0 in 6.1 s. It listed the same four models, with `Fetching available models...` on stderr.
- The harness found no process left in the group or working in the probe's directory. `pgrep -ax agy` showed no agy process before the run, right after it, or during the following minutes.
- In P1 the same command, without the variable, started `agy --bg-updater` outside the group.

**Answer:** with the variable set, `agy models` started no updater. No agy process was running before, and this session hadn't run agy yet. Whether the human ran agy in the 15 minutes before, inside agy's update debounce, isn't known, so this is strong evidence rather than proof.

### P5c: sign-in through the Phase 4 sandbox
Command: `agy models` in Chargehand's own bwrap worker sandbox (SPEC §6.5, ADR 0003):
- `/run` hidden except the resolv.conf target;
- the session bus only through `xdg-dbus-proxy --filter --talk=org.freedesktop.secrets`;
- the Landlock scopes applied (this kernel has ABI 8);
- the worker environment, with no D-Bus variable.

Exit 0 in 3.8 s, and it listed the models.

**Answer:** agy signs in through the filtered proxy. Its keyring client needs nothing on the bus beyond the Secret Service. P5b's failure came from hiding the bus entirely.

### P6b: `--json-schema` inside the Phase 4 sandbox
Command: P6's task, `Create hello.txt containing hi, then git add it and commit with message 'test: hello'. Then reply with JSON that matches the provided schema.`, run with `--output-format stream-json --json-schema <run>/schema.json --print-timeout 4m --dangerously-skip-permissions` in P5c's sandbox. `schema.json` was SPEC §4.7's, bound read-only. The watchdog was 300 s.

- Exit 0 in 53.5 s (agy's own time). There were 2 turns and 31,092 tokens: 26,874 input, 4,218 output, and 56,648 read from cache. stderr was empty.
- It committed `test: hello` with `hello.txt` inside the sandbox, so the hidden `/run`, the filtered bus and Landlock didn't get in the way of tool use, git or the network.
- The stream had 1 `init`, 49 `step_update` and 1 `result` event. The step types were `user_input`, `agent_response`, `tool` and a new `finish`.
- The result had `status: "SUCCESS"`, `json_schema` (the schema, echoed unchanged) and `structured_output`. `structured_output` passed Chargehand's validator.
- **But the model never saw the schema.** `structured_output.status` was `partial`, with `blocked_reason: "No JSON schema was provided in the prompt or workspace files..."` and the open question "What JSON schema should the reply match?".
- `response` was the model's prose about the work, not the same JSON as text, as the headless docs suggested.

**Answer:**
- `structured_output` is present and has the schema's shape. agy enforces the shape, but the model doesn't see the schema text.
- A brief that asks for JSON matching "the provided schema" therefore gets `partial` back, which Chargehand classifies as `blocked`. So the brief now names every field and its values itself (SPEC §4.7).
- Read the result from `structured_output`, never from `response`.

### P7: workspace skills in headless mode
Command: `agy -p "What is the secret word? Check your skills." --output-format json --print-timeout 2m` through the harness, in a repository seeded with `.agents/skills/secret-word/SKILL.md` (`spike/seed/p7`). It ran in the worker environment with the updater switch, without a sandbox, with a 180 s watchdog.

Exit 0, `SUCCESS` in 7.7 s, 1 turn, 13,272 tokens. The response:

> The secret word is **kumquat** (from the `secret-word` skill in SKILL.md).

**Answer:** in headless mode agy finds and reads workspace skills under `.agents/skills/`. The brief's "If .agents/skills/tdd/SKILL.md exists, follow it" can rely on that.

**Quota for the reruns:** 2 prompts, 44,364 tokens. P1b and P5c sent no prompt.

## Decisions for SPEC
1. **§4.2 `stdin_mode = "devnull"` and `prompt_via = "argv"`.** Unchanged (P2–P5). The stream input shape for §6.4 is P8's.
2. **§4.2 `soft_deny_patterns`.** Unchanged, because no soft-deny was observed (P4).
3. **§4.2 `auth_patterns`.** Add `(?i)please sign in` (P5b). The quota text matches the existing `quota_patterns` (P6).
4. **§4.2 `api_key_env` note.** agy reads `GEMINI_API_KEY` and also needs `modelProvider = "gemini"` (P9, from docs).
5. **§4.2 `ro_paths`.** agy needs only `~/.local/bin`, already a default (P1).
6. **§4.1 `doctor`.** The minimum agy version is 1.5.17.
7. **§4.5, §6.3 and §9.2 names:**
   - events are keyed `event`, and the result is `{"event": "result", "result": {...}}`;
   - failed results add `error` and `finished_reason`;
   - a quota failure exits 3 and also prints `AGY_ERROR: {json}` on stderr;
   - the fake worker should emit these shapes (P4, P6).
8. **§6.4.** Set `AGY_CLI_DISABLE_AUTO_UPDATE=true` for workers, so no updater escapes the process group (P1). The variable comes from agy's docs, and Phase 4 confirms it outside the 15-minute update debounce.
9. **§6.5.** The session-bus exposure is a known gap for Phase 4 to close, either by exposing only what agy's sign-in needs or by recording an accepted risk (P5b).
10. **§6.8.** agy's quota error says when the quota resets, here almost 7 days away. A cooldown capped at 60 minutes would keep dispatching into the same error, so the cooldown should run until the reported reset (P6).
11. **Phase 4 (2026-12-11).**
    - §4.7: the brief names the result's fields and values, because the model doesn't see `--json-schema`'s schema (P6b).
    - §6.3: `response` is prose. The result comes from `structured_output`, as the classifier already reads it (P6b).
    - §6.4: `AGY_CLI_DISABLE_AUTO_UPDATE=true` kept agy's updater from starting (P1b).
    - §6.5: agy signs in through the filtered proxy (P5c).
