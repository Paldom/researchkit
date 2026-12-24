# AGENTS.md

researchkit: define a topic, research everywhere with an LLM council —
parallel AI web search synthesized into one cited report. Greenfield typed
Python library, src layout (`src/researchkit`), tests in `tests/`,
Python >=3.11, managed entirely by uv.

## Commands

- Install/sync: `uv sync`
- Lint: `uv run ruff check .` (auto-fix: `uv run ruff check --fix .`)
- Format: `uv run ruff format .` (verify: `uv run ruff format --check .`)
- Type check: `uv run mypy src`
- Test: `uv run pytest --cov -q` (the branch-coverage ratchet comes from
  `[tool.coverage.report] fail_under` in pyproject.toml — the one place it lives)
- Full gate (run before calling any task done):
  `uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest --cov -q`

## Environment

- Use `uv` for everything — never `pip install`, `poetry`, or bare `python`.
  Add dependencies with `uv add <pkg>` (dev: `uv add --dev <pkg>`).
- Never edit `uv.lock` by hand; it changes only via uv commands.
- Tool versions are pinned (ruff==0.15.20, mypy==2.1.0); don't work around a
  pin, update it deliberately.

## Running the tool costs real money

Every live run spends. Test with the smallest thing that proves the change:

- **Prefer the harness path.** `--preset harness` / `advise` / `council` bill
  logged-in CLI subscriptions, not API keys. For pipeline smoke tests the
  keyless providers cost nothing at all — use them first:
  `--providers hackernews skillsh arxiv stackexchange openalex`
- **Minimum iterations.** One small run, then stop. Do not re-run to admire
  the output. `--days 7`, a narrow `--providers`, `--no-site-research`.
- **Every run ends in three Claude Code writer calls** (report body, then the
  lead and the article in parallel), billed to the subscription. Even a
  keyless smoke run pays for those three. `researchkit republish <project>`
  re-runs only those three on frozen research (no provider calls), which is
  the cheap way to test a writing change. The brain that follows is free
  (stdlib brainkit).
- **Keyword sources get seed queries**: a run with a keyless or GitHub
  source and no `--keywords` makes one quick improver-model call (subscription
  on harness presets) for search queries before those sources run.
  `RESEARCHKIT_SEED_QUERIES=0` skips it.
- **A field gets a second search pass**: when the first pass tabulates 8 or
  more named tools, the fast harness slots (grok, kimi, gemini) run one more
  web call each for the names still missing, beside the meta-summary, cut at
  `GAP_FILL_TIMEOUT_S` (10 minutes). Subscription slots only; an API-billed
  slot is never run twice.
- **The body writer runs beside the entity ledger**: Claude Code calls
  (subscription, about one per 15,000 words of archive plus one) list every
  named tool, vendor and standard in the archived sources for the report's
  Landscape section and `landscape.md` (71 calls, 6 at a time, about 6 minutes
  on a 546-page archive).
- **Every cited repository gets a reader**: one Claude Code agent per cloned
  repo (up to 20 a run, 8 at a time, on the `ledger`/`claude` slot's model;
  about a minute and $0.7-1 of plan usage each on Sonnet) before the report is
  written. It has Read, Glob and Grep inside the clone and no settings from
  it; keep it that way, the code is untrusted. `RESEARCHKIT_REPO_LESSONS=0`
  turns it off for a smoke test.
- **Then the article is finished with `/deslop` and a figure**: `/deslop` is
  one Claude Code session (after `npx skills update` checks the noslop skills
  for new versions); the figure is two `claude-opus-5-6` sessions at `medium`
  effort (an HTML draft, then a review of its render), screenshotted to PNG by
  headless Chrome. `RESEARCHKIT_ARTICLE_FINISH=0` turns the pass off for a
  smoke test.
- **A stop is a `BaseException`** (`RunCancelled`): the pipeline is fail-open, so
  never catch it with the failures, and put `safe_point()` only where everything
  so far is on disk. Look at the web UI on a fake service, not on a real run.
- **Never boost to smoke-test.** `--boost` and `explore` fan out into many
  sub-runs and multiply cost by the fan-out. They are for real research, not
  verification.
- **Ten runs at once, machine-wide.** Every run holds one of
  `RESEARCHKIT_MAX_CONCURRENT_RUNS` (default 10) cross-process slots. Over the
  cap a run waits, then fails — it does not queue forever silently. Check what
  is spending with `researchkit runs`; a boosted run takes one slot per
  sub-query.
- **researchkit never invokes researchkit.** If you are a coding-agent CLI that
  researchkit spawned (`RESEARCHKIT_NESTED` is in your env), do not shell out to
  `researchkit`/`uv run researchkit` — answer from your own web search. Every
  entrypoint refuses that call anyway (exit 2): each nested run starts more
  agents that do the same, which is exponential, not a fan-out.
- **Verify what actually ran, not what you typed.** `provider_models` in
  `result.json` names the resolved model per slot. A plain id (`grok-4.6`)
  means the API billed you; `grokcli:grok-4.6` means the subscription did.
  Check it before claiming a run was free. Claude is always a harness
  (`claude:<model>`): researchkit has no Anthropic API route, and the
  `harness_only` presets (`harness`, `harness-fast`) refuse any LLM step that
  would bill an API — search APIs like Perplexity and Exa are still allowed.
- Some providers bill **per source**, not per token, and a boosted run can
  fan out into many sub-runs. Cost scales with the fan-out, not with how
  long you waited.

## Updating model pins

Model ids drift; three places own them:

- **Harness preset** (`advise`/`council`/`explore`, UI "harness only"): the
  `harness:` block in `models.yaml` — research slots, summarizer/improver,
  council members and boss.
- **Flagship set** (`advise --max`, `advise-session --max`, the advise-max
  skill): `MAX_EFFORT_HARNESSES` in `src/researchkit/cli.py`.
- **Article figure**: `ILLUSTRATION_MODEL` / `ILLUSTRATION_EFFORT` in
  `src/researchkit/article_finish.py`.

Steps:

1. List what each CLI offers today (no model calls, free): `grok models`,
   `agy models`, codex reads `~/.codex/models_cache.json` (slug +
   `supported_reasoning_levels`), kimi aliases live in its `config.toml`, `pi --list-models zai`,
   `copilot help config`.
   Claude Code has no list — ids come from Anthropic's model docs.
2. Edit the pins above. Effort is `@<tier>`, never part of the id (except
   agy, which bakes it into the id), and never above `xhigh`.
3. Sync the prose that names them: `README.md` (harness defaults line) and
   `.claude/skills/{advise,advise-max,council,explore}/SKILL.md`; grep the old
   id to catch the rest.
4. `uv run researchkit doctor --preset harness` flags dead pins in seconds.
5. Re-copy the changed skills to the global install (real folders, not
   symlinks): `cp .claude/skills/<name>/SKILL.md ~/.agents/skills/<name>/`.
6. Run the full gate.

## Strictness policy — exemptions only shrink

This repo is strict from day one. Never loosen a gate to get green:

- mypy runs `strict = true` on `src`. No new `# type: ignore` without a
  specific error code and a reason; never disable strict flags.
- ruff uses an explicit `select` list in `pyproject.toml`. Add rules if you
  like; never remove rules or add ignores to silence a finding you can fix.
- Coverage `fail_under` is a branch-coverage ratchet in `pyproject.toml`
  (65 as of 2026-10-21). It may go up, never down.
- No skipping/deleting failing tests, no `|| true`, no `--no-verify`, no
  `pragma: no cover` on reachable code.

## Definition of done

- The full gate above passes locally before you present work as complete.
  Run it; do not assume.
- Public API changes update docstrings/README in the same change.
- The package ships `py.typed`; every public function stays fully annotated.

## Review boundaries

- Flag — do not silently change — anything touching dependency declarations,
  `uv.lock`, `pyproject.toml` gate config, `.github/workflows/`, or `.claude/`.
- New dependencies require explicit human sign-off; verify the package exists
  and is established before adding it.

## Conventions

- src layout: importable code only under `src/researchkit`; tests never live
  in `src`.
- `known-first-party = ["researchkit"]` — import the package absolutely, no
  relative imports across modules.
- Tests use plain pytest + hypothesis where it pays; `filterwarnings = error`
  means fix warnings, don't suppress them.
