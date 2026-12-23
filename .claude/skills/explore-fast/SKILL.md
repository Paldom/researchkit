---
name: explore-fast
description: Runs a time-boxed explore (boosted, subscription-only, cited research) on five CLIs - Codex in fast mode, Claude Code on Opus 5.6, Antigravity, Grok CLI, Kimi Code CLI - and the keyless sources, capped at 15 minutes per call, so it finishes in about 20-30 minutes. Use for "quick explore", "explore-fast", "research this but don't take an hour", or a cited report under a deadline. Not for maximum depth (use explore) or opinions (use advise/council).
argument-hint: "<topic>"
---

# explore-fast — explore, on a clock

## Purpose

Same pipeline and same output as [explore](../explore/SKILL.md): a council
refines and decomposes the topic, parallel sub-investigations research it with
web search, a super-summary synthesizes, zero API keys. The difference is that
every step is picked for time-value. Providers run concurrently, so a run is
exactly as slow as its slowest member. Research time per slot on this machine
(the 20-30 minute total is an estimate from these, not yet timed end to end):

| Slot                                    | Time          | Measured                                                     |
| --------------------------------------- | ------------- | ------------------------------------------------------------ |
| claude (`claude-opus-5-6`)              | 9.5 min       | one topic, 2026-12-23                                        |
| openai (`codex:gpt-6.3-astra:fast`)     | 5.3 min       | one topic, 2026-12-23                                        |
| kimi (`kimicli:kimi-code/k3`)           | 4 min, p90 10 | about 120 runs                                               |
| gemini (`agy:gemini-4-hydrogen-medium`) | 1 min, p90 18 | about 120 runs, on gemini-3.8-flash-high                     |
| grok (`grokcli:grok-4.7`)               | 1 min, p90 32 | about 120 runs, on grok-4.6; the tail is what the cap is for |
| keyless (hackernews, skillsh, …)        | seconds       |                                                              |

Three levers do the work: Codex's fast mode (`codex:gpt-6.3-astra:fast`, more
of the ChatGPT plan's usage per answer); the rest of the `harness-fast` preset in
`models.yaml` (`claude-sonnet-5-6` for the report writers and the entity ledger, a
council without Codex, effort `medium`); and `RESEARCHKIT_CLI_TIMEOUT=900`, which
ends a straggler instead of waiting an hour for it. Opus 5.6 has no fast mode on
a subscription, so it runs at normal speed.

## When to use / when NOT to use

Use when a cited, multi-source report is wanted on subscriptions and the clock
matters: a deadline, or a first pass before a deeper run. NOT for: maximum depth
(`explore` gives every researcher twice the time, adds GLM and has Opus write;
it takes 30-90 minutes), quick opinions (`/advise`,
`/council`), or maximum breadth (API providers harvest more citations faster).

## Workflow

1. **Pick the output directory first**, exactly as `explore` does: with a
   gitignored `.local/` in the project you are in,
   `git check-ignore -q .local && export RESEARCHKIT_PROJECTS_DIR="$PWD/.local/research"`;
   otherwise output goes to `projects/`.

2. Run from the researchkit repo root (or `--directory` a checkout):

   ```bash
   RESEARCHKIT_CLI_TIMEOUT=900 uv run researchkit explore "TOPIC" --days 7 \
     --preset harness-fast \
     --providers openai claude gemini grok kimi \
     hackernews skillsh arxiv stackexchange openalex
   ```

   `--materials` / `--ingest <brain>` / `--no-raw` work as in `explore`. In a
   hurry, drop `openai claude` from the list: they are the slowest two.

3. It is alive, not hung: `[boost]` heartbeat lines on stderr track the
   council, each sub-project's providers, and the super-summary. A provider
   that hits the 15-minute cap is stopped and logged; the run continues. Codex,
   Claude and Kimi keep what they had found by then (Claude writes its answer
   from its notes, up to 10 more minutes).

4. Outputs land under `<projects-dir>/<timestamp>_<topic>/` (the absolute
   path is printed as `wrote: …`): sub-reports in `subprojects/*/report.md`,
   the super-summary as the parent `report.md`, plus each sub-project's
   `article.md`, `skill/SKILL.md` (when the research supports one),
   `materials/` and `brain/`.

5. Relay the super-summary; point at the sub-reports for depth. The
   `**Coverage:**` line at the end of each report names any provider the cap
   cut, so the reader knows what is missing.

## What you give up

- Research time: `explore` lets each CLI call run 30 minutes, this one 15.
- Opus as the writer of the reports and articles (it researches, and the boss
  that writes the super-summary is `claude-opus-5-6@medium`).
- GLM (pi) as a researcher.
- Nothing else: site research is off in both skills (Exa is a search API
  that keeps runs from being zero-key, and a web UI connector was the
  86-minute outlier in the last full explore). `harness-fast` is
  `harness_only`, so no LLM step can fall back to an API.

## Failure modes

- All CLIs in the preset must be signed in; there is no API fallback.
  `uv run researchkit doctor --preset harness-fast` checks every pin in
  seconds — run it before a run, not after 20 minutes.
- The cap applies to every CLI call, including the council, the boss and the
  writers. If stderr shows the super-summary timing out, raise it for that
  run (`RESEARCHKIT_CLI_TIMEOUT=1500`) rather than removing the provider list.
- Budget: many subscription calls per run (council + 3 sub-projects × 5 CLI
  providers + writers), Codex's at the fast-mode rate and Claude's on Opus.
  Don't loop it casually.
