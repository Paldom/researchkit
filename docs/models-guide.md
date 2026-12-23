# models.yaml — configuration guide

`models.yaml` at the repo root maps every pipeline step to a model and sets
the run knobs, grouped into named **presets**. Pick one with `active_preset:`
(or per run: `explore --preset harness`, API `{"preset": "..."}`; the UI's
preset picker and "Harness only" toggle set the same thing).

## Preset anatomy

```yaml
presets:
  my-preset:
    description: One line shown in the CLI/UI
    harness_only: false # true = every LLM step must run on a CLI harness
    providers: [] # run default when the caller names none (harness presets set theirs)
    site_research: null # true/false run default; null = on
    models:
      openai: gpt-6-luna # provider slots — one per provider
      gemini: agy:gemini-4-hydrogen-high
      grok: grokcli:grok-4.7
      claude: claude:claude-sonnet-5-6 # research slot + entity ledger + verify
      writer: claude:claude-sonnet-5-6 # report body, lead, article, /deslop, rubric; omitted = claude
      kimi: kimicli:kimi-code/k3.1-pro
      summarizer: gemini-3.8-flash # cross-provider meta-summary
      site_summarizer: gemini-3.5-flash-lite
      improver: gpt-6-luna # topic improvement + keyword generation
    reasoning_effort: medium # providers that support it
    perplexity_search_type: fast # fast | auto | pro
    tavily_search_depth: fast # basic | advanced | fast | ultra-fast
    claude_max_budget: 5.0 # USD cap per Claude CLI call
    council: # boost/advise/council members
      members: [claude:claude-opus-5-6@xhigh, codex:gpt-6.3-astra]
      boss: claude:claude-opus-5-6
    boost:
      enabled: false # `--boost`/`explore` force it per run
      max_subprojects: 5
```

## Model spec grammar

A slot or council member is either a **plain API model id** or a **CLI-backed
spec** that routes the step through a logged-in coding-agent CLI
(subscription billing, no API key):

| Spec                | Backend                      | Auth                | Example                                                   |
| ------------------- | ---------------------------- | ------------------- | --------------------------------------------------------- |
| plain id            | provider API                 | API key from `.env` | `gpt-6-luna`, `grok-4.6`                                  |
| `codex[:<model>]`   | Codex CLI (`codex exec`)     | ChatGPT login       | `codex:gpt-6.3-astra`                                     |
| `agy[:<model>]`     | Antigravity CLI              | Google account      | `agy:gemini-4-hydrogen-high` (`agy models` lists ids)     |
| `grokcli[:<model>]` | Grok CLI (`grok -p`)         | `grok login`        | `grokcli:grok-4.7` (`grok models` lists ids)              |
| `kimicli[:<alias>]` | Kimi Code CLI (`kimi -p`)    | `kimi login`        | `kimicli:kimi-code/k3.1-pro`, `kimicli:kimi-code/k3`      |
| `pi[:<model>]`      | pi coding agent (`pi -p`)    | `pi auth login zai` | `pi:glm-5.4` (`pi --list-models zai` lists ids)           |
| `copilot[:<model>]` | GitHub Copilot CLI           | `copilot login`     | `copilot:gemini-4-neon` (`copilot help config` lists ids) |
| `claude[:<model>]`  | Claude Code CLI              | Claude subscription | `claude:opus`, `claude:claude-sonnet-5-6`                 |
| `deep[:<model>]`    | Claude Code `/deep-research` | Claude subscription | `deep:claude-sonnet-5-6` (opt-in only — slow, expensive)  |

Rules:

- The part after the colon is the **underlying model**, passed to the CLI
  verbatim (`claude:opus` uses the CLI's alias resolution); a bare prefix
  (`codex`, `claude`) uses that CLI's default model. Bare `claude-*` ids
  remain accepted as the legacy spelling of `claude:<id>`.
- **Claude has no API route.** Every Claude step (the `claude` research
  slot, the report writers (body, lead, article), council members, the boss, the super-summary,
  `advise-session`) runs on the Claude Code CLI against your claude.ai
  login. researchkit strips `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`,
  `ANTHROPIC_BASE_URL` and `CLAUDE_CODE_USE_BEDROCK` / `_VERTEX` /
  `_FOUNDRY` / `_MANTLE` from its env (`CLAUDE_CODE_OAUTH_TOKEN`, a
  subscription token, is kept). `doctor` fails the Claude checks when
  Claude Code would still bill an API, e.g. through an `apiKeyHelper` in
  its settings. `result.json` records the slot as `claude:<model>`.
- **`@<effort>` suffix** (council members and the boss): per-member
  reasoning effort where the CLI supports it — `codex:gpt-6.3-astra@xhigh`,
  `claude:claude-opus-5-6@xhigh`, `grokcli:grok-4.7@xhigh`,
  `copilot:gemini-4-neon@medium`. Antigravity bakes
  effort into the model id (`-high`/`-medium`/`-low`); Kimi Code takes it
  from its own config.toml `[thinking]`.
- **`codex:<model>:fast`** runs that model in Codex's fast mode (service tier
  `fast`): quicker answers for more of the ChatGPT plan's usage. It works
  wherever a `codex:` spec does, before any `@<effort>`
  (`codex:gpt-6.3-astra:fast@medium`), and shows in `result.json`. Claude Code
  has no equivalent here: Opus 5.6 has no fast mode on a subscription, and on
  older models it bills usage credits instead of the plan.
- **`ledger`** (optional) is the model for the Claude calls whose number grows
  with the archive: the entity ledger and `verify`. Omitted, they run on the
  `claude` slot. `harness-fast` sets it so Opus can research while those calls
  stay on Sonnet.
- **`copilot:` answers, it does not research.** It works as a council member,
  boss, summarizer, improver or `advise` member, with no tools; no research
  slot takes it, and `advise-session` skips it.
- **`pi:` is the GLM Coding Plan.** pi has no web search of its own, so the
  research slot gets z.ai's two MCP tools (search and page reader) and
  nothing else: no shell, no file tool. Each call runs in a throwaway pi
  config directory, so your own pi settings, extensions and MCP servers are
  not used. The key is the one `pi auth login zai` stored; a `ZAI_API_KEY`
  in `.env` is not used for it.
- CLI-backed specs work in **every slot**: provider slots, council
  members/boss, `summarizer`, `site_summarizer`, and `improver` (prefer
  codex/agy/grokcli in summary slots; `claude:` runs under the default $3
  CLI budget). Caveats: `site_summarizer` is high-volume — a CLI spec is
  slower than the Gemini API — and a CLI `site_summarizer` for the youtube
  connector only summarizes fetched transcripts (native video understanding
  needs the Gemini API).
- The **`github`** slot names the model behind its github.com-restricted
  web search (OpenAI Responses API). A CLI spec there (`codex:gpt-6.3-astra`)
  runs the provider subscription-only instead: GitHub REST search plus
  analysis on that harness, with the API-only web-search phase skipped.
- Keys `models:` doesn't recognize as built-in slots become **plugin model
  slots** (e.g. `youtube: gemini-3.8-flash`); a sibling `plugins:` block
  passes per-plugin option dicts.
- **Model ids drift.** `researchkit doctor [--preset <name>]` checks every
  pin in a preset against the live CLI model lists and your `.env` keys
  before a run spends anything.
- **CLI-backed slots get a 30-minute wall clock** for a full answer, and 5
  minutes for short pipeline steps (keyword generation, per-provider
  summaries) that already degrade gracefully. Harnesses reason for minutes:
  a dense prompt at a top effort tier can run past 10, and a tighter clock
  loses that slot's answer entirely. `RESEARCHKIT_CLI_TIMEOUT=<seconds>`
  overrides both, and takes precedence over `PROVIDER_HTTP_TIMEOUT`. A
  wall-clock timeout is never retried — at these budgets it means the
  workload is too big, not that the network hiccuped.

## `harness_only` presets

`harness_only: true` makes a preset subscription-only for **LLM work**: the
research slots a run selects (`openai`, `gemini`, `grok`, `claude`, `kimi`,
`github`, LLM plugins), `summarizer`, `site_summarizer`, `improver`, every
council member and the boss must be CLI specs (or `deep:`). Search APIs —
`perplexity`, `tavily`, `brave`, `exa` site research, the keyless providers —
stay allowed. A run that would bill an LLM API is refused before anything
spends, naming each offending `slot=spec`; `researchkit doctor` reports the
same thing up front (pipeline steps fail, an API-only research slot such as
`glm` warns, since only selecting it is refused).

## Preset run defaults

`providers:` and `site_research:` are used only when a run doesn't name its
own (`--providers`, `--no-site-research`, the API's `providers`/`site_research`).
`harness` and `harness-fast` declare their zero-key sets and turn site research
off, so `researchkit "topic" --preset harness-fast` alone is the time-boxed,
subscription-only run. The CLI's `explore`, the MCP explore tool and the web UI's
"Harness only" mode all read the set from here.

## The presets that ship

- `default` — latest models, best quality (API keys).
- `optimal` / `optimal_quality` / `budget_friendly` — benchmarked cheap/fast
  tradeoffs (API keys).
- `harness` — `harness_only`: every LLM step on logged-in CLIs (Perplexity,
  Tavily and Exa search may still use their keys; `glm` has no harness route
  and is refused). Used by `advise`, `council`, `explore`, and the UI's
  "Harness only" mode.
- `harness-optimal` — `harness_only`, every harness and angle, cost-tuned:
  the Claude research slot and the entity ledger (repeated per boost
  sub-run) run Sonnet 5.6, while the steps with a handful of calls (writers,
  council, boss and boost super-summary, summarizer, improver) run the
  flagships. Effort never below medium.
- `harness-fast` — `harness` on a clock, for the `explore-fast` skill. Also
  `harness_only`. Providers run concurrently, so a run is as slow as its
  slowest member: Codex researches in fast mode (`:fast`) and Opus 5.6 at
  normal speed, beside `agy` / `grokcli` / `kimicli`. The reports and the
  entity ledger are written on `claude-sonnet-5-6`, the council has no Codex,
  and effort is `medium`. The skill adds `RESEARCHKIT_CLI_TIMEOUT=900`, so a
  straggler is stopped instead of waited for.
- `hybrid` — CLI subscriptions for reasoning (codex/grokcli/claude slots,
  summarizer, improver) + API endpoints for breadth (gemini, perplexity,
  tavily, exa, site research). Select per run: `--preset hybrid` (works on
  classic runs too, not just `explore`).

Precedence: per-run `--preset` > the `active_preset` in the sidecar state
(set via the UI or `models.yaml`). A `models.yaml` in your current working
directory overrides the repo one entirely.
