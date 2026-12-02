# Research notes (checked Dec 2, 2026)

Background for the decisions in the SPEC and ADRs. Everything here is paraphrased. Follow the links for the exact wording.

## Is the setup allowed?
- **Antigravity FAQ** ([link](https://antigravity.google/docs/faq)):
  - **Allowed:** running the unmodified Antigravity harness through its supported interfaces. Its examples include a third-party UI over the Agent Client Protocol, calling it as a tool or subagent from another harness, and headless mode.
  - **Not allowed:** repurposing it as a raw model proxy for an external agent loop; modifying or bypassing its runtime; using its entitlements or OAuth tokens inside third-party software; sharing, pooling or reselling entitlements across users.
  - **Penalty:** suspension of Antigravity access, with an appeal path. The FAQ says the rest of the Google account isn't affected.
  - **The wording has moved.** A forum post from Oct 27, 2026 quoted an earlier FAQ that called wrapping `agy` in another application unsupported on consumer plans. The FAQ as read on Dec 2, 2026 permits it and doesn't separate plans. Re-read the FAQ before relying on this.
- **Forum replies** on discuss.ai.google.dev. Treat them as guidance, not policy: the pages show no staff badge.
  - Orchestrating the official binary in headless mode is fine if the tool never touches credentials or backend endpoints. Many concurrent unattended processes on one personal account will hit per-minute limits (HTTP 429) and may trip abuse detection. For high volume, the reply recommends AI Studio API keys or Vertex AI. ([thread](https://discuss.ai.google.dev/t/is-orchestrating-the-official-agy-cli-headless-mode-from-paperclip-allowed-on-a-personal-google-ai-pro-account/184785))
  - One person using an orchestrator to cycle several paid AI Pro accounts around quota limits was called a Terms of Service violation, with a risk of suspension across all those accounts. ([thread](https://discuss.ai.google.dev/t/one-person-several-paid-google-ai-pro-accounts-may-a-local-orchestrator-use-them-with-the-official-agy-cli/185460))
  - Another reply said one person manually switching between two paid accounts is permitted. ([thread](https://discuss.ai.google.dev/t/google-antigravity-using-two-separate-paid-google-ai-pro-accounts/190436)) The replies conflict. Automated rotation is the risky case, and Chargehand supports neither.
- **February 2026 enforcement:** Google suspended Antigravity access for accounts that used its OAuth through third-party tools such as OpenClaw and OpenCode, citing load on its backend. ([The Register](https://www.theregister.com/2026/02/23/google_antigravity_compute_burden/))
- **False positives:** some users who say they ran only the official IDE or CLI were also suspended. Compliant use lowers the risk; it doesn't remove it. That's one more reason to keep the default concurrency low.
- **The lead:** Claude Code runs as shipped, on the user's own plan. Chargehand never touches Claude credentials.

## The worker: `agy` in headless mode
- **Docs:** [antigravity.google/docs/cli/headless](https://antigravity.google/docs/cli/headless).
  - Flags: `-p`/`--print`, `--output-format text|json|stream-json`, `--input-format stream-json`, `--json-schema`, `--continue`, `--conversation`, `--model`, `--effort`, `--agent`, `--dangerously-skip-permissions`, `--sandbox`, `--print-timeout`.
  - The JSON envelope carries a status, a response, `structured_output` and `usage`.
  - An action that can't get approval is soft-denied: the run continues, exits 0, and prints a notice on stderr.
  - Credentials come from an earlier interactive sign-in.
- **Known issue:** `agy -p` hanging in non-TTY subprocesses on Linux ([issue #318](https://github.com/google-antigravity/antigravity-cli/issues/318)). It's closed as obsolete, but later reporters still see it on 1.2.x.
- **Skills:** Antigravity reads workspace skills from `.agents/skills/`, and still reads the older `.agent/skills/`. `npx skills add <repo> -a antigravity` writes there. ([Firecrawl guide](https://www.firecrawl.dev/blog/antigravity-skills))

## Plans and costs
- **Antigravity** ([plans](https://antigravity.google/docs/plans), [CloudZero summary](https://www.cloudzero.com/blog/google-antigravity-pricing/)):
  - Free tier: a weekly quota.
  - Google AI Pro ($19.99 a month): a quota that refreshes every five hours, up to a weekly limit.
  - Ultra: $99.99 (5x) or $199.99 (20x).
  - Users have reported unpredictable quota cuts through 2026.
- **Gemini API**, for `api_key` mode ([pricing](https://ai.google.dev/gemini-api/docs/pricing)):
  - Gemini 3.x Flash models were on introductory pricing of about $0.75 input and $3.75 output per million tokens through Dec 31, 2026. Standard pricing from Jan 1, 2027 is about $1.50 and $7.50.
  - Free-tier traffic is used to improve Google's products. Never use the free tier on client code.
- **Claude Pro:** Claude Code shares one usage pool with Claude chat. It has a 5-hour window and a weekly cap.

## Matt Pocock's skills (MIT)
- **Catalogue** ([aihero.dev/skills](https://www.aihero.dev/skills)): 27 skills. Install with `npx skills@latest add mattpocock/skills`, or `claude plugins install mattpocock-skills` for Claude Code.
- **`/to-tickets`** ([page](https://www.aihero.dev/skills-to-tickets)):
  - With the local markdown tracker, it writes `.scratch/<feature-slug>/issues/<NN>-<slug>.md`, numbered in dependency order, each with a "Blocked by" section.
  - Each ticket should fit in one fresh context.
  - Dispatch is manual: the frontier is the tickets with no open blockers.
- **`/implement`** ([page](https://www.aihero.dev/skills-implement)):
  - One ticket per fresh session. It drives `/tdd` at agreed seams and commits on the current branch.
  - `/tdd` asks for confirmation before testing at an unconfirmed seam. A headless worker can't answer, which is why the brief states the seams as agreed.
  - Several sessions in one checkout collide.
- **`/implement-spec`**: runs the ready tickets in parallel subagents, each in its own worktree, onto one integration branch. Chargehand follows the same pattern with `agy` workers instead of Claude subagents, so implementation spends Google's quota rather than Claude's.
- **`/code-review`** ([page](https://www.aihero.dev/skills-code-review)):
  - Two axes, standards and spec, each in its own subagent.
  - It should run in a fresh session, and its findings are hypotheses.
  - The `chargehand-reviewer` agent adapts this rubric.

## Existing tools, and why build anyway
- **[agtx](https://github.com/fynnfluegge/agtx)** (Apache-2.0, about 1.7k stars, Rust):
  - a terminal kanban with git worktrees and tmux;
  - an experimental orchestrator agent, with Claude Code over MCP;
  - supports Antigravity, and merges locally without pushing.
  - The closest existing match. Try it first if you'd rather not build.
- **[orkestra](https://github.com/andyyaro/orkestra)** (Apache-2.0, early stage):
  - a director with a deterministic kernel, worktrees and the user's own verify commands;
  - the implementer and the reviewer must be different agents;
  - work lands on an integration branch.
  - Close to this design, but very young.
- **[agy-staff](https://github.com/keli-wen/agy-staff)** (MIT, about 800 stars):
  - a Claude Code plugin with `agy` personas (implementer, reviewer, researcher) and background jobs;
  - no worktree isolation, and agents run unrestricted by default.
- **[antigravity-for-claude-code](https://github.com/yuting0624/antigravity-for-claude-code)** (MIT, about 400 stars):
  - a routing policy and a delegate subagent.
  - It reported about 27% lower cost than Claude alone on one large task. Its hand-off mode showed 0.58× the cost per passing task, but that saving disappeared at the unit price the project was actually billed. Expect modest savings and measure them (Phase 5).
- **Why build Chargehand anyway:**
  - None of these combines clone-level isolation and a sandbox with gates the tool runs itself, a fresh-context Claude review, plumbing-only integration, and Matt Pocock's ticket format.
  - The glue is small.
  - It fits the portfolio theme: checks that make AI agents' work trustworthy.
  - If Phase 0 says NO-GO, use agtx or agy-staff by hand instead.
