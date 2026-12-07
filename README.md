<h1 align="center">
  <img src="assets/icon.svg" alt="researchkit icon" width="112">
  <br>
  researchkit
</h1>

<h4 align="center">Ask many AI search providers one question at once, and get one cited report with every source archived.</h4>

<p align="center">
  <a href="#quick-start">Quick start</a> •
  <a href="#what-you-get">What you get</a> •
  <a href="#how-it-works">How it works</a> •
  <a href="#features">Features</a> •
  <a href="#commands">Commands</a> •
  <a href="#documentation">Docs</a>
</p>

<p align="center">
  <a href="https://github.com/Paldom/researchkit/actions/workflows/ci.yml"><img src="https://github.com/Paldom/researchkit/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="License: MIT"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/python-3.11%2B-blue" alt="Python 3.11+"></a>
</p>

<p align="center">
  <img src="docs/assets/how-it-works.png" alt="One topic goes to many search providers and one cited report comes back with every source archived. The topic is asked in parallel of search APIs, agent CLIs and keyless sources; the cited pages are archived; a synthesis writes one cited report from them; you keep report.md and a research pack of claims, materials and a brain" width="100%">
</p>

researchkit is for developers, analysts and agent builders who need to know what
the web says about a topic, with sources they can check. Every AI search
provider sees a different slice of the web and gives a confident, partial
answer. researchkit asks them all, downloads the pages they cite, and writes one
report from that evidence. It is a command-line tool with a web UI and an MCP
server.

## What you get

- 🌐 **The whole web's view, not one slice.** OpenAI, Gemini, Grok and
  Perplexity at once, plus optional Tavily, Claude, GitHub, GLM, Kimi, Brave,
  OpenAlex and Exa.
- 🧾 **Sources you can check.** Every fact carries a citation and its date; the
  cited pages are downloaded before the report is written.
- 📦 **A pack, not just an answer.** Report, article, landscape, one row per
  cited claim, the archived pages and a brain, in one folder.
- 🔑 **Runs without API keys too.** `explore`, `advise` and `council` use the
  coding-agent CLIs you are logged into.
- 🛟 **A failure costs you nothing twice.** A slow or failing provider never
  blocks the rest, and a killed run resumes from the answers it already paid
  for.
- 🧠 **Feeds what comes next.** [brainkit](https://github.com/Paldom/brainkit)
  grows it into a memory, [skillskit](https://github.com/Paldom/skillskit) into
  a skill.

One deliberate tradeoff: runs take a few minutes and spend API credits across
providers. Breadth over speed.

## Quick start

You need Python 3.11+ and [uv](https://docs.astral.sh/uv/). One provider key is
enough to try it; providers without a key are skipped.

```bash
git clone https://github.com/Paldom/researchkit && cd researchkit
uv sync --all-extras
cp .env.example .env    # add at least one provider API key
uv run researchkit "developer sentiment on AI coding agents" --days 7
```

A progress log per provider, then the report is printed and the run is saved in
a folder of its own:

```text
wrote: /path/to/researchkit/projects/<timestamp>_<topic>
next steps:
  compounding memory : brainkit --brain ./brain ingest '<that folder>'
  one-shot skill     : /skill-from-research '<that folder>'  (in an agent session)
  pack contract      : docs/research-pack.md
```

| In the folder                 | What it is                                                                                               |
| ----------------------------- | -------------------------------------------------------------------------------------------------------- |
| `report.md`                   | The cited report, breadth-first: TL;DR, In brief, finding sections, Sources with their publication dates |
| `article.md`                  | A publication-ready article, with a figure in `article-assets/`                                          |
| `landscape.md`                | Every tool, vendor and standard the sources name, when the topic is a field                              |
| `claims.jsonl`                | One row per cited sentence: the handoff unit for brainkit and skillskit                                  |
| `evidence.md`, `providers.md` | The report's appendices                                                                                  |
| `materials/`                  | The cited pages themselves, downloaded before the report is written                                      |
| `brain/`                      | A brainkit brain over those materials (when brainkit is installed)                                       |
| `result.json`, `run.log`      | The raw data and the log, so a run can be inspected and resumed                                          |

![A terminal session: one researchkit command prints a cited report on a topic and the folder it wrote, and listing that folder shows the report, the article, the claims, the archived materials and a brain](docs/demo/demo.gif)

<sub>Illustrative session, compiled from <a href="docs/demo/demo.json">docs/demo/demo.json</a>: nothing was executed, every line is from a real run, shortened.</sub>

## How it works

1. **Ask.** The topic goes to every active provider at the same time. A slow or
   failing provider never blocks the rest.
2. **Archive.** Every cited page is downloaded, and every cited GitHub
   repository is read, before any writing starts.
3. **Write.** One report is written from that evidence, with a citation on each
   fact and the date it applies to.
4. **Hand off.** The folder is a versioned research pack that
   [brainkit](https://github.com/Paldom/brainkit) ingests and
   [skillskit](https://github.com/Paldom/skillskit) turns into a skill.

<details>
<summary><b>How the report is made, step by step</b></summary>

| Step            | What happens                                                                                                                                                                    |
| --------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Search          | Every pass ends with an uncapped "Entities mentioned" table and a "Not covered" list; each fact carries its date or version                                                     |
| Keyword sources | Hacker News, arXiv, OpenAlex, Stack Exchange, skills.sh and GitHub get one short query per phrase, written by one quick model call (`RESEARCHKIT_SEED_QUERIES=0` skips it)      |
| Long tail       | A field of 8 or more names gets one more web pass on the fast subscription slots (Grok CLI, Kimi, Antigravity) for what is missing; 10-minute ceiling, no API slot runs twice   |
| Writing         | Three Claude Code calls: the body, then the lead and the article in parallel; the newer of two disagreeing sources wins                                                         |
| Landscape       | Code renders an entity ledger: top ten per category in `report.md`, everything in `landscape.md`. A name no archived page contains is listed as unverified, without a citation  |
| Article finish  | [`/deslop`](https://github.com/Paldom/noslop) strips AI-writing tells without touching a citation, link or number; Claude Fable 5.2 at `xhigh` designs a figure, saved as a PNG |

- The finish steps run in empty temp directories with a tool allowlist and no
  web or MCP access. `RESEARCHKIT_ARTICLE_FINISH=0` skips them;
  `RESEARCHKIT_CHROME` points at the browser.
- On "Ontology" (2026-11-28) the long-tail pass took a report from 8 to 66 of
  84 tools its owner knew of.
- On request: `researchkit skill <project>`; `researchkit score <project>` (one
  judge call against the writers' rubric, writes `rubric.json`);
  `researchkit verify <project>` (labels each row of `claims.jsonl` `supported`,
  `unsupported`, `contradicted` or `unavailable` into `claims.labels.jsonl`; an
  unarchived source is never support).

</details>

## Why researchkit

|                  | One AI search tool                | researchkit                                                 |
| ---------------- | --------------------------------- | ----------------------------------------------------------- |
| What it searches | One provider's view               | Up to 12 providers plus keyless sources, in parallel        |
| What you keep    | An answer with links              | The answer, the cited pages and one row per cited claim     |
| A provider fails | No answer                         | The run goes on; the report says which slots failed         |
| Without API keys | Depends on the tool               | `explore` runs on your coding-agent subscriptions           |
| Time and cost    | **Seconds to a minute, one bill** | A few minutes, credits across providers: breadth over speed |

## Features

| Feature                    | What you get                                                                               |
| -------------------------- | ------------------------------------------------------------------------------------------ |
| **Parallel providers**     | Four by default, twelve more opt-in, social and web queried separately; one cited analysis |
| **Archived sources**       | Every cited page as markdown; cited GitHub repos read and summarised                       |
| **Subscription-only mode** | `advise`, `council` and `explore` on your logged-in agent CLIs, zero API keys              |
| **Council mode**           | `--boost`: models refine the topic and split it into parallel sub-investigations           |
| **Preflight and presets**  | `researchkit doctor` before any spend; `--preset optimal` for the cheap-and-fast setup     |
| **Reproducible runs**      | `config.json`, `result.json`, `report.md`, `run.log`; a killed run resumes                 |
| **Web UI and MCP server**  | Watch providers live in a browser; start research from any MCP client, local or remote     |
| **Brains**                 | Many runs feed one brainkit brain; a run starts from what the brain already knows          |

## Commands

| Command                                               | What it does                                                   |
| ----------------------------------------------------- | -------------------------------------------------------------- |
| `researchkit "topic" [--days N]`                      | Research a topic and archive its sources                       |
| `researchkit "topic" --boost`                         | The same, split into sub-investigations by a council of models |
| `researchkit "topic" --brain <name>`                  | Research, then feed the run into a brain                       |
| `researchkit explore "topic"`                         | Boosted research on subscription CLIs only                     |
| `researchkit advise "question"` / `council "…"`       | Every harness answers side by side; or one synthesized answer  |
| `researchkit doctor`                                  | Preflight the preset: no tokens spent                          |
| `researchkit run <project>`                           | Resume or re-run a project                                     |
| `researchkit materials <project>` / `repos <project>` | Archive sources or read cited repositories after the fact      |
| `researchkit score <project>` / `verify <project>`    | Grade the report; label each claim against its source          |
| `researchkit brain create` / `add` / `list`           | Shared brains                                                  |
| `researchkit list` / `runs` / `plugins`               | Projects; runs collecting now; installed plugins               |
| `researchkit-server` / `researchkit-mcp`              | The web UI on `127.0.0.1:8000`; the MCP server                 |

Prefix each with `uv run` inside the checkout. `uv run researchkit --help` lists
every command and flag.

## Configuration

Keys live in `.env` (see [`.env.example`](.env.example)); models, presets,
budgets and CLI-backed modes in [`models.yaml`](models.yaml)
([guide](docs/models-guide.md)).

| Setting                                                                 | Default              | Effect                                                               |
| ----------------------------------------------------------------------- | -------------------- | -------------------------------------------------------------------- |
| `OPENAI_API_KEY`, `GEMINI_API_KEY`, `XAI_API_KEY`, `PERPLEXITY_API_KEY` | unset                | The four default providers; one without a key is skipped             |
| `--providers a,b`                                                       | the four above       | Choose providers, including the opt-in and keyless ones              |
| `--preset NAME`                                                         | `default`            | Switch the whole pipeline, e.g. `optimal`, `harness`, `harness-fast` |
| `--no-materials` / `--materials-limit N`                                | archive every source | Skip or cap the source download                                      |
| `RESEARCHKIT_PROJECTS_DIR`                                              | `./projects`         | Where runs are written                                               |
| `RESEARCHKIT_MAX_CONCURRENT_RUNS`                                       | `10`                 | The cap on runs collecting at once; `0` disables it                  |
| `RESEARCHKIT_AUTH_TOKEN`                                                | unset                | Required before the web UI binds a non-loopback host                 |

<details>
<summary><b>Every provider, its key and what it adds</b></summary>

Volumes and domain profiles come from ~290 logged runs and a 14-run benchmark.
The first four are on by default; the rest are opt-in via `--providers`.

| Provider       | Key                          | What it adds                                                                                            |
| -------------- | ---------------------------- | ------------------------------------------------------------------------------------------------------- |
| OpenAI         | `OPENAI_API_KEY`             | Agentic web search; ~50 sources a run: Reddit, GitHub, arXiv, news                                      |
| Gemini         | `GEMINI_API_KEY`             | The only first-party Google Search grounding                                                            |
| Grok (xAI)     | `XAI_API_KEY`                | Native X search, the highest volume (~110 sources a run). No key: `grok: grokcli`                       |
| Perplexity     | `PERPLEXITY_API_KEY`         | Fresh news and media; strongest on YouTube, Instagram, Facebook                                         |
| Tavily         | `TAVILY_API_KEY`             | ~40 clean sources a run, zero failures in 149 logged runs                                               |
| Claude         | Claude Code subscription     | The `claude` CLI, never the Anthropic API; strong on Hacker News, dev.to. Cut off, it reports `partial` |
| GitHub         | `GITHUB_TOKEN`               | Real repos, issues and PRs. `github: codex:<model>` analyzes on the harness                             |
| GLM (Z.ai)     | `GLM_API_KEY`                | Cheap generalist, ~20 sources. No key: `glm: pi:glm-5.4`                                                |
| Kimi           | `KIMI_API_KEY`               | Moonshot's server-side web search. No key: `kimi: kimicli`                                              |
| Exa            | `EXA_API_KEY`                | Embeddings-first search with full text; also powers site research                                       |
| Brave          | `BRAVE_API_KEY`              | An independent index plus forum threads; the cheap tier requires public attribution                     |
| OpenAlex       | keyless (`OPENALEX_MAILTO`)  | Peer-reviewed literature with DOIs; says "not relevant" instead of padding                              |
| Hacker News    | keyless                      | Stories ranked by points, windowed by `--days`                                                          |
| skills.sh      | keyless                      | Agent Skills ranked by install counts                                                                   |
| arXiv          | keyless                      | Preprints, months before peer review indexes them                                                       |
| Stack Exchange | keyless (300 requests a day) | Which answer worked, by votes and accepted answers                                                      |

</details>

## Use it from an AI agent (MCP)

```bash
claude mcp add researchkit -- uv run --directory /path/to/researchkit researchkit-mcp
```

Any other client: `"command": "uv"`,
`"args": ["run", "--directory", "/path/to/researchkit", "researchkit-mcp"]`
under `mcpServers`. The tools (`research`, `list_research_projects`,
`get_research_report` and more) are [listed below](#remote-access-over-mcp).

## Web UI

A React dashboard on a FastAPI backend; the CLI does not need it.

```bash
cd web && npm install && npm run build && cd ..
uv run researchkit-server        # http://127.0.0.1:8000, API docs at /api/docs
```

| You can      | How                                                                                                                                        |
| ------------ | ------------------------------------------------------------------------------------------------------------------------------------------ |
| Run and read | Submit a topic, watch each provider live; tabs for report, article, skill and brain                                                        |
| Feed a brain | The **Brain** picker lists workspaces and shared brains, remembers the last one; "None" opts out. "save to brain…" attaches an earlier run |
| Expose it    | Set `RESEARCHKIT_AUTH_TOKEN` (`Authorization: Bearer <token>`); a non-loopback bind is refused without it                                  |

## Subscription-only mode (no API keys)

Logged into Claude Code, Codex, Antigravity (`agy`), the Grok CLI, Kimi Code or
pi (GLM Coding Plan)? researchkit runs entirely on those subscriptions.

```bash
uv run researchkit doctor     # preflight: logins, model ids, keys; no tokens spent
```

| Command                                 | What it does                                                                                    | Time       |
| --------------------------------------- | ----------------------------------------------------------------------------------------------- | ---------- |
| `advise "question"`                     | Every harness answers, side by side. `--context-file notes.md` appends context                  | ~1–5 min   |
| `advise-session "q"`                    | The same in a persistent, read-only session; follow up with `--session <id>`                    | ~1–5 min   |
| `council "question"`                    | Lensed answers, then one synthesis with convergence and dissent. `-v` shows every answer        | ~2–10 min  |
| `explore "topic"`                       | Boosted research on six CLI providers plus keyless sources: `--days`, `--materials`, `--ingest` | ~15–30 min |
| `explore "topic" --preset harness-fast` | Time-boxed: no Codex (30–55 min a call); `RESEARCHKIT_CLI_TIMEOUT=900` drops a straggler        | ~15–25 min |

<details>
<summary><b>Guarantees, defaults, and the same commands as Agent Skills</b></summary>

- **No LLM API is billed.** The `harness` and `harness-fast` presets are
  `harness_only`: a run that would bill an LLM API is refused before it spends.
  Search APIs (Perplexity, Tavily, Exa) stay allowed; `explore` keeps site
  research off, so the run is zero-key.
- **Claude never has an API route**, in any preset: `ANTHROPIC_API_KEY` and the
  cloud switches are stripped from its environment.
- **Defaults** (members, boss, models, per-member `@<effort>`) are in the
  `harness` preset of [`models.yaml`](models.yaml); change them there or per run
  with `--harnesses`, `--boss`, `--preset`. The spec grammar is
  `<harness>:<model>[@<effort>]` ([guide](docs/models-guide.md)).
- **The web UI** has the same thing as a "Harness only (no API keys)" toggle.

### The same commands, as Agent Skills

`advise`, `advise-max`, `advise-session`, `council`, `explore` and
`explore-fast` ship as [Agent Skills](https://agentskills.io) under
[`.claude/skills/`](.claude/skills/) and `.agents/skills/`, with the same
guarantee: logged-in subscriptions only, no API keys read.

```bash
npx skills add Paldom/researchkit          # all detected agents (70+)
npx skills add Paldom/researchkit -a codex # or a specific agent
```

</details>

## Archive the sources (materials)

On by default, and every cited source is fetched: the pack is what brainkit
ingests and skillskit skillifies, and a truncated archive drops evidence the
report cites.

```bash
uv run researchkit "your topic" --no-materials            # report only
uv run researchkit "your topic" --materials-limit 25      # cap the fetch at 25 sources
uv run researchkit materials <project>                    # archive an earlier run
```

| Fact         | Detail                                                                                   |
| ------------ | ---------------------------------------------------------------------------------------- |
| Where        | `projects/<run>/materials/`: frontmattered markdown plus an `index.json` manifest        |
| How          | SSRF-guarded, deduplicated, politely paced; pages reduced to main content (trafilatura)  |
| PDFs         | From their text layer (pypdf); scanned or encrypted ones stay link-only (`pdf_unparsed`) |
| Boosted runs | Each sub-project archives its own sources                                                |
| Wrappers     | Every run prints `wrote: <path>`; `RESEARCHKIT_PROJECTS_DIR` pins the output             |

## Remote access over MCP

Run research on the machine with the CLI subscriptions and drive it from
anywhere else. The server speaks stdio by default, or Streamable HTTP.

> [!WARNING]
> **There is no authentication.** Anyone who can reach the port can start runs
> that spend your subscription quota. It binds `127.0.0.1` unless you pass
> `--host`; use a private tunnel, not a public bind.

```bash
# on the research machine: loopback only
uv run researchkit-mcp --http --port 8765

# from the client machine
ssh -N -L 8765:127.0.0.1:8765 you@research-machine
claude mcp add --transport http researchkit http://127.0.0.1:8765/mcp
```

| Tool                                                     | What it does                                                                                |
| -------------------------------------------------------- | ------------------------------------------------------------------------------------------- |
| `explore_start(topic, days, materials)`                  | Starts a boosted subscription-only run, returns a `run_id` at once                          |
| `explore_status(run_id)`                                 | Status, stage, elapsed: poll this                                                           |
| `cancel_run(run_id)`                                     | Stops a run: kills its harness CLIs, keeps what landed                                      |
| `explore_report(run_id)`                                 | The super-summary once it is done                                                           |
| `research(topic, days, providers, preset)`               | One plain run, blocking (1–5 min)                                                           |
| `list_research_projects()` / `get_research_report(name)` | Read the archive on that machine                                                            |
| `get_research_artifact(name, artifact, note)`            | `article`, `skill`, `brain` (index or a note), `claims`, `materials` (manifest or one file) |

Explore is start, poll, read because a run takes 15–40 minutes, longer than a
client holds a tool call open. Run ids live in memory: a restart forgets them,
the finished projects stay on disk. The `explore-remote` skill wraps all of it.

<details>
<summary><b>Other clients, a network bind, and the host check</b></summary>

```bash
uv run researchkit-mcp --http --host 0.0.0.0 --port 8765                 # bind beyond loopback
codex mcp add researchkit --transport http --url http://<host>:8765/mcp  # Codex CLI
claude mcp list                                                          # verify
```

- **JSON config** (Claude Desktop, Cursor):
  `{ "mcpServers": { "researchkit": { "type": "http", "url": "http://<host>:8765/mcp" } } }`.
  Local only, the client spawns it:
  `{ "mcpServers": { "researchkit": { "command": "researchkit-mcp" } } }`.
- **Host check.** `Host` and `Origin` are validated (DNS-rebinding defense), so
  a browser on your machine cannot be tricked into driving it. A tunnel or LAN
  hostname needs `--allow-host name:port` (repeatable); `--allow-host '*'` turns
  the check off.
- **Tailscale.** Bind to the tailnet address and pass
  `--allow-host <machine>.<tailnet>.ts.net:8765`.
- **Wider exposure.** Put a reverse proxy with auth in front of it.

</details>

## Runaway protection

Every run holds one slot while it collects, so no mix of terminals, web-UI
requests, scripts or fan-outs puts more than the cap on the wire at once.

```bash
uv run researchkit runs        # what is collecting right now, and the cap
```

| Fact             | Detail                                                                                                                                   |
| ---------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| The cap          | `RESEARCHKIT_MAX_CONCURRENT_RUNS`, default 10; `0` disables it. A boosted run takes one slot per sub-query                               |
| Across processes | Slots in `~/.researchkit/runs`, claimed with `O_EXCL`; a dead process's slot is reclaimed                                                |
| At the limit     | Alerts as the pool fills (`run_slots_high`), pauses up to `RESEARCHKIT_RUN_SLOT_WAIT_S` (300 s), then fails with `TooManyConcurrentRuns` |
| Recursion guard  | A researchkit started inside a coding-agent CLI it spawned is refused (`RESEARCHKIT_NESTED`)                                             |

## Mine the cited repositories

Cited GitHub repositories are primary artifacts. researchkit clones each one,
reads it and keeps the reading, inside every run by default, so the report is
written from it.

```bash
uv run researchkit run <project> --no-repos        # skip it
uv run researchkit run <project> --keep-clones     # keep the source trees too
uv run researchkit repos <project>                 # after the fact, on a finished run
```

| Fact        | Detail                                                                                                                    |
| ----------- | ------------------------------------------------------------------------------------------------------------------------- |
| Bounds      | Top 5 cited repos, 3 workers, 30s each, a 90-second deadline; what finished is used, and nothing can raise                |
| The extract | `repos/<owner>-<name>.md`: manifest, README and `docs/`, public surface, directory shape; `repos/SUMMARY.md` indexes them |
| The clone   | Deleted once its extract is written. Two repos came to 68 KB                                                              |
| In the pack | A copy in `materials/`, listed in `index.json` with `origin: repo_extract`                                                |
| Trust       | A repository is authoritative about itself; its README's claims about the field are claims                                |

## Resume an interrupted run

Each provider's answer is written to `projects/<run>/partial/<provider>.json`
the moment it lands, so a killed run keeps what it paid for. The run prints
which providers it reuses; `partial/` goes once `result.json` supersedes it.

```bash
uv run researchkit run <project>               # resumes from partial/ (default)
uv run researchkit run <project> --no-resume   # re-query every provider
```

## Build a brain from your research

| Kind                                 | What it is                                                                                                                                                                                                    |
| ------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| The run's own brain                  | `projects/<run>/brain/`, built when [brainkit](https://github.com/Paldom/brainkit) is installed: a topic note, a note per source, the report's sections, an index. A landscape adds category and entity pages |
| A shared brain                       | Many runs feed one brain. A run with `--brain` also starts from what the brain knows: matching notes join the evidence as "(earlier research)" sources                                                        |
| A brainkit workspace (brainkit 0.5+) | `--brain` takes a [workspace](https://github.com/Paldom/brainkit/blob/main/docs/workspace.md) by name or path; the pack is kept under `raw/research/`                                                         |

```bash
uv run researchkit brain create team-notes          # under ~/.researchkit/brains (RESEARCHKIT_BRAINS_DIR)
uv run researchkit "your topic" --brain team-notes  # research, then ingest into it
uv run researchkit brain add team-notes projects/<earlier-run>
uv run researchkit brain list                       # runs and notes per brain
```

<details>
<summary><b>Names, workspaces, boosted runs, and doing it by hand</b></summary>

- The web UI, the HTTP API (`/api/brains`) and the MCP server
  (`research(brain=…)`, `list_brains`, `brain_context`) take the same names.
- A name that is both a shared brain and a workspace is refused: pass the path.
- On a machine that is not the workspace's writer, the run is queued for the
  writer and researchkit says so (`brainkit sync` sends it).
- `brainkit research` re-runs a workspace's standing topics and queued
  questions through researchkit:
  [Research on a schedule](https://github.com/Paldom/brainkit/blob/main/docs/workspace.md#research-on-a-schedule).
- A boosted run gets one brain, on the parent, over the whole study.
  `researchkit materials <run> --refresh` rebuilds it; the UI's Brain tab
  browses it.
- By hand: `brainkit --brain <dir> ingest projects/<run>` then
  `brainkit --brain <dir> search "question"`. In one command, with brainkit
  installed into researchkit's environment
  (`uv pip install -e ../brainkit --python .venv/bin/python`):
  `uv run --no-sync researchkit "topic" --materials --ingest ../brainkit/brain`.
- Sources cited by several runs merge into single notes. Both repositories ship
  skills under `.claude/skills/`, so an agent can drive this itself.

</details>

## Plugins

Providers and site connectors are plugins: the built-in ones use the same
registry, so an installed plugin behaves like a built-in. Install the package,
set the key it declares, done.

```bash
# inside your own project: the dependency lands in YOUR manifest
uv add "researchkit-plugin-example @ git+ssh://git@github.com/you/researchkit-plugin-example@v0.1.0"
echo 'EXAMPLE_API_KEY=…' >> .env
uv run researchkit plugins # → researchkit-plugin-example 0.1.0 [active]
```

`researchkit plugins` shows each plugin's status, version and origin; every run
records the active versions in `result.json`.

**Safety.** A plugin is Python in your process: no sandbox, installing it is
the trust decision. researchkit adds key-based activation, per-plugin
quarantine, an API-version handshake, name-collision rejection, a kill switch
(`RESEARCHKIT_NO_PLUGINS=1`) and an exact allowset
(`RESEARCHKIT_PLUGINS=dist-a,dist-b`).

<details>
<summary><b>Writing a plugin, and developing against a checkout</b></summary>

### Writing a plugin

One entry point that returns a manifest:

```toml
# pyproject.toml: depend on "researchkit", then declare the entry point
[project.entry-points."researchkit.plugins"]
example = "researchkit_plugin_example.plugin:MANIFEST"
```

```python
# researchkit_plugin_example/plugin.py
from researchkit.plugin_api import (
    BaseSiteConnector, ConnectorContext, ConnectorSpec, PluginManifest,
    SiteItem, SiteItemSummary,
)

class ExampleConnector(BaseSiteConnector):
    site_name = "example"
    def search(self, query, published_after, limit):
        return [SiteItem(site="example", query=query, title="…", url="…",
                         content="full text here", content_kind="article")]
    def summarize(self, topic, item):
        return SiteItemSummary(tldr=["…"])
    def popularity_score(self, item):
        return 0.0

MANIFEST = PluginManifest(
    api_version=1,
    connectors=(ConnectorSpec("example", lambda ctx: ExampleConnector(),
                              requires_env=("EXAMPLE_API_KEY",)),),
)
```

| Rule                                 | Detail                                                                                                              |
| ------------------------------------ | ------------------------------------------------------------------------------------------------------------------- |
| Import only `researchkit.plugin_api` | Everything else is private. `ProviderSpec` works the same way; set `is_llm` and `supports_improver` honestly        |
| Fill `SiteItem.content`              | With `content_kind` (`article`, `transcript`, `summary`) when pages cannot be fetched; core writes all files        |
| Runs by default                      | Set `default_enabled=False` for connectors that log in or scrape walled sites; still selectable with `--sites NAME` |
| Bundled connectors                   | youtube, medium, substack and stealth (webui, linkedin, medium_stealth) run by default                              |
| Optional hooks                       | `search_batch`, `summarize_batch`, `popularity_label`, `sequential = True`, `needs_keywords = False`                |
| Configuration                        | A preset's `plugins:` block and `models: {example: some-model}` arrive in the factory's context                     |

### Developing against a researchkit checkout

Never `uv add` a plugin inside this repo: it edits the committed manifests and
CI rejects it. Install editables into the venv only:

```bash
uv pip install --python .venv/bin/python -e . -e ../researchkit-plugin-example
uv run --no-sync researchkit plugins
```

`uv run` without `--no-sync` restores the lockfile state and removes them.
`local-plugins/` and `local-plugins.txt` are gitignored scratch for this.

</details>

## From research to a public skill

researchkit works alone. With its two siblings it covers the way from a question
to a skill others can install: **researchkit** digs,
[brainkit](https://github.com/Paldom/brainkit) remembers,
[skillskit](https://github.com/Paldom/skillskit) packages. One research run,
two outcomes:

| Next step            | How                                                                     |
| -------------------- | ----------------------------------------------------------------------- |
| Grow a memory        | `--brain <name>`, the UI's **Brain** picker, or `brainkit ingest <run>` |
| Ship a skill         | skillskit's `/skill-from-research <run>` in an agent session            |
| Use it from an agent | `npx skills add Paldom/researchkit`, or the MCP server                  |

The five steps end to end are in
[brainkit's README](https://github.com/Paldom/brainkit#readme).

## Limitations

- **Runs take minutes and spend credits** across providers. For a quick answer,
  one search tool is the better choice.
- **The servers are unauthenticated by default.** Both bind `127.0.0.1`; the MCP
  server over HTTP has no authentication at all, so use a private tunnel.
- **A plugin is Python in your process.** There is no sandbox: installing a
  package is the trust decision.
- **A citation is provenance, not truth.** `verify` labels each claim against
  its archived source; nothing checks the source itself.
- **Scanned or encrypted PDFs stay link-only**: cited, but not archived.

## Documentation

| Document                                  | What is in it                                              |
| ----------------------------------------- | ---------------------------------------------------------- |
| [Research pack](docs/research-pack.md)    | The contract of a run's folder, for brainkit and skillskit |
| [models.yaml guide](docs/models-guide.md) | Model specs, presets and effort levels                     |

## Contributing

```bash
uv sync --all-extras && uv run pre-commit install
uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest --cov -q
```

Development starts with [CONTRIBUTING.md](CONTRIBUTING.md); the conventions for
agent-assisted work are in [AGENTS.md](AGENTS.md). [Changelog](CHANGELOG.md) ·
[Security](SECURITY.md)

## License

MIT. See [LICENSE](LICENSE).
