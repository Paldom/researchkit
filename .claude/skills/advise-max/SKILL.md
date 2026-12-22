---
name: advise-max
description: Asks the cutting-edge flagship of every logged-in coding-agent CLI at maximum reasoning effort (Claude Opus 5.6 @max, Codex GPT-6.3 Astra @ultra, Gemini 4 Hydrogen XHigh, Grok 4.7 @xhigh, Kimi K3.1 Pro) the same question, side by side — subscription auth, zero API keys. Use when the user wants the strongest possible second opinions, "ask the best models", "max-effort advice", "advise-max", or a hard question worth top-tier reasoning. Not for quick/cheap opinions (use advise), a synthesized answer (use council), or web research (use explore).
argument-hint: "<question>"
---

# advise-max — flagship models, maximum effort, side by side

## Purpose

`advise`, but every member is the strongest model its harness offers, at the
highest reasoning tier the CLI accepts. Slower and much heavier on
subscription quota than plain `/advise` — reserve it for questions that
deserve it.

## Workflow

1. Run from the researchkit repo root (or `--directory` a checkout):

   ```bash
   uv run researchkit advise "QUESTION" --max
   ```

   `--max` is the flagship set — today `claude:claude-opus-5-6@max`,
   `codex:gpt-6.3-astra@ultra`, `agy:gemini-4-hydrogen-xhigh`,
   `grokcli:grok-4.7@xhigh`, `kimicli:kimi-code/k3.1-pro` — defined once as
   `MAX_EFFORT_HARNESSES` in `src/researchkit/cli.py`. Change a flagship there
   and this skill, `advise --max` and `advise-session --max` all follow; pass
   `--harnesses <spec…>` instead of `--max` to override for one run.
   `--context-file notes.md` appends context, same as `/advise`.

2. Relay each `## <harness-spec>` answer side by side, attributed — no
   merging (run `/council` with these same `--harnesses` for synthesis).

Model notes (Claude verified live 2026-12-22, Codex 2026-12-15; Antigravity
listed 2026-11-29 but not callable, its quota was exhausted; Grok and Kimi
unchanged since 2026-10-20): Claude Code's flagship is `claude-opus-5-6`
(Opus 5.6, answers at `--effort max`; it replaced Fable 5.2).
`gpt-6.3-astra` is the advise-max Codex pick
(newest in Codex's own list, answered 2026-12-15; `gpt-6.2-astra` and
`gpt-6-astra` are earlier generations; the harness presets run it at medium for
research). Effort is a REASONING TIER, never part of the model id —
pass `-m gpt-6.3-astra` with `model_reasoning_effort`, since an id like
`gpt-6.3-astra-ultra` does not exist. Astra accepts `ultra` and `xhigh`;
`ultra` is what this skill uses. Antigravity lists real ids (`agy models`
prints `<id>\t<display name>`) and bakes the thinking level into the id, so
pass `agy:gemini-4-hydrogen-xhigh` (Gemini 4 Hydrogen; `-high`, `-medium`
and `-low` exist too, and `gemini-3.8-flash-high` is no longer listed) — no
quoting, and a `@high` suffix does nothing. The Grok CLI's effort ceiling rose to `xhigh` (`max` is still
rejected: "use one of: xhigh, high, medium, low"); `grok models` offers
`grok-4.7` (default since 2026-10-20), `grok-4.7-build-fast`, `grok-4.6` and
`grok-4.5`. Kimi Code has no effort flag —
`kimicli:kimi-code/k3.1-pro` runs at the CLI config's `[thinking]` effort. Effort
tiers and model ids drift — `uv run researchkit doctor --preset harness`
catches dead pins in seconds, and when a member fails with an "unknown
effort/model" error, trust the CLI's error text over these notes.

## Failure modes

- Same isolation as `/advise`: a member out of quota ("usage limit",
  "Individual quota reached") or not logged in fails alone, reason inline.
- Ultra/max tiers multiply token burn per answer — expect ~2–15 min and
  meaningful subscription usage per run. A long, multi-question prompt can
  push a single member past 10 minutes; harness calls get a 30-minute
  budget for exactly that reason (`RESEARCHKIT_CLI_TIMEOUT=<seconds>`
  raises or lowers it). Do not shorten it to "speed the run up" — that is
  what used to turn codex into a `*failed: timed out*` line.
