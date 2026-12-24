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
  <a href="https://skills.sh/Paldom/researchkit"><img src="https://skills.sh/b/Paldom/researchkit" alt="skills.sh"></a>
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
| `lessons.md`                  | What the code of the cited repositories teaches, each lesson with its files                              |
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

| Step           | What happens                                                                                                   |
| -------------- | -------------------------------------------------------------------------------------------------------------- |
| Search         | Every pass ends with an "Entities mentioned" table and a "Not covered" list; each fact carries its date        |
| Writing        | Three Claude Code calls: the body, then the lead and the article; the newer of two disagreeing sources wins    |
| Landscape      | Top ten per category in `report.md`, everything in `landscape.md`; an unconfirmed name is marked unverified    |
| Article finish | [`/deslop`](https://github.com/Paldom/noslop) strips AI-writing tells; a figure is designed and saved as a PNG |

On request: `researchkit skill`, `score` and `verify <project>`. The folder's
contract: [docs/research-pack.md](docs/research-pack.md).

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

| Feature                    | What you get                                                                     |
| -------------------------- | -------------------------------------------------------------------------------- |
| **Parallel providers**     | Four by default, twelve more opt-in; one cited analysis                          |
| **Archived sources**       | Every cited page as markdown; cited GitHub repos read and summarised             |
| **Subscription-only mode** | `advise`, `council` and `explore` on your logged-in agent CLIs, zero API keys    |
| **Council mode**           | `--boost`: models refine the topic and split it into parallel sub-investigations |
| **Preflight and presets**  | `researchkit doctor` before any spend; `--preset optimal` for cheap and fast     |

## Commands

| Command                                               | What it does                                                  |
| ----------------------------------------------------- | ------------------------------------------------------------- |
| `researchkit "topic" [--days N]`                      | Research a topic and archive its sources                      |
| `researchkit "topic" --boost`                         | The same, split into sub-investigations by a council          |
| `researchkit "topic" --brain <name>`                  | Research, then feed the run into a brain                      |
| `researchkit explore "topic"`                         | Boosted research on subscription CLIs only                    |
| `researchkit advise "question"` / `council "…"`       | Every harness answers side by side; or one synthesized answer |
| `researchkit doctor`                                  | Preflight the preset: no tokens spent                         |
| `researchkit run <project>`                           | Resume or re-run a project, or a boosted run's missing parts  |
| `researchkit materials <project>` / `repos <project>` | Archive sources or read cited repositories after the fact     |
| `researchkit score <project>` / `verify <project>`    | Grade the report; label each claim against its source         |
| `researchkit brain create` / `add` / `list`           | Shared brains                                                 |
| `researchkit list` / `runs` / `plugins`               | Projects; runs collecting now; installed plugins              |
| `researchkit-server` / `researchkit-mcp`              | The web UI on `127.0.0.1:8000`; the MCP server                |

Prefix each with `uv run` inside the checkout. Full list of commands and flags:
`uv run researchkit --help` and `uv run researchkit <cmd> --help`.

## Configuration

Keys live in `.env` (see [`.env.example`](.env.example)); models, presets,
budgets and CLI-backed modes in [`models.yaml`](models.yaml)
([guide](docs/models-guide.md)).

| Setting                                  | Default              | Effect                                                                       |
| ---------------------------------------- | -------------------- | ---------------------------------------------------------------------------- |
| `--providers a,b`                        | the four defaults    | Choose providers, including opt-in and keyless ones                          |
| `--preset NAME`                          | `default`            | Switch the pipeline: `optimal`, `harness`, `harness-fast`, `harness-optimal` |
| `--no-materials` / `--materials-limit N` | archive every source | Skip or cap the source download                                              |
| `RESEARCHKIT_PROJECTS_DIR`               | `./projects`         | Where runs are written                                                       |

<details>
<summary><b>Every provider, what it needs and what it adds</b></summary>

The first four are on by default; a provider without its key is skipped.

| Provider                                                | Needs                              | Adds                                                               |
| ------------------------------------------------------- | ---------------------------------- | ------------------------------------------------------------------ |
| OpenAI                                                  | `OPENAI_API_KEY`                   | Agentic web search, ~50 sources a run                              |
| Gemini                                                  | `GEMINI_API_KEY`                   | First-party Google Search grounding                                |
| Grok (xAI)                                              | `XAI_API_KEY` or `grok: grokcli`   | Native X search, the highest volume                                |
| Perplexity                                              | `PERPLEXITY_API_KEY`               | Fresh news and media, strong on video                              |
| Tavily                                                  | `TAVILY_API_KEY`                   | ~40 clean sources a run                                            |
| Claude                                                  | Claude Code subscription           | The `claude` CLI, never the Anthropic API                          |
| GitHub                                                  | `GITHUB_TOKEN`                     | Real repos, issues and pull requests                               |
| GLM (Z.ai)                                              | `GLM_API_KEY` or `glm: pi:glm-5.4` | Cheap generalist, ~20 sources                                      |
| Kimi                                                    | `KIMI_API_KEY` or `kimi: kimicli`  | Moonshot's server-side web search                                  |
| Exa                                                     | `EXA_API_KEY`                      | Embeddings-first search with full text                             |
| Brave                                                   | `BRAVE_API_KEY`                    | An independent index plus forum threads                            |
| OpenAlex, Hacker News, skills.sh, arXiv, Stack Exchange | keyless                            | Papers with DOIs, ranked stories, skills, preprints, voted answers |

</details>

## Use it from an AI agent (MCP)

```bash
claude mcp add researchkit -- uv run --directory /path/to/researchkit researchkit-mcp
```

Any other client runs the same command under `mcpServers`. The tools are
[listed below](#remote-access-over-mcp).

## Web UI

A React dashboard on a FastAPI backend; the CLI does not need it.

```bash
cd web && npm install && npm run build && cd ..
uv run researchkit-server        # http://127.0.0.1:8000, API docs at /api/docs
```

Start as many researches as you like and leave the page: they run on the server,
and the page finds them again after a reload.

| Button     | What it does                                                                              |
| ---------- | ----------------------------------------------------------------------------------------- |
| **Pause**  | Finishes the step the run is in, then holds it. Nothing you have paid for is lost         |
| **Stop**   | Ends it now. Finished steps are kept; the calls in progress are cut and may count as used |
| **Resume** | Goes on from the last finished step, also after a failure or a restarted server           |

A boosted run names the parts that failed, in the page and at the top of its
report, and **Run the missing part** runs only those. A failure says what kind it
is: a login that expired, a quota and when it is back. The **Brain** picker feeds
a run into a brain; the brain used last is offered first but never preselected.

On a Mac the server holds off idle sleep while a run is active. It takes no
commands from other websites, and a non-loopback bind is refused without
`RESEARCHKIT_AUTH_TOKEN`.

## Subscription-only mode (no API keys)

Logged into Claude Code, Codex, Antigravity (`agy`), the Grok CLI, Kimi Code or
pi (GLM Coding Plan)? researchkit runs entirely on those subscriptions.
`uv run researchkit doctor` checks logins and model ids without spending tokens.

| Command                                 | What it does                                                    | Time       |
| --------------------------------------- | --------------------------------------------------------------- | ---------- |
| `advise "question"`                     | Every harness answers, side by side                             | ~1–5 min   |
| `council "question"`                    | Lensed answers, then one synthesis with convergence and dissent | ~2–10 min  |
| `explore "topic"`                       | Boosted research on six CLI providers plus keyless sources      | ~15–30 min |
| `explore "topic" --preset harness-fast` | Codex in fast mode, Sonnet writes, smaller council              | ~20–30 min |

No LLM API is billed: the `harness` presets refuse a run that would bill one,
and Claude never has an API route. Defaults are in the `harness` preset of
[`models.yaml`](models.yaml) ([guide](docs/models-guide.md)). The same commands
install as Agent Skills: `npx skills add Paldom/researchkit`.

## Archive the sources (materials)

On by default, and every cited source is fetched: the pack is what brainkit
ingests and skillskit turns into skills. `--no-materials` gives the report only,
`--materials-limit 25` caps the fetch, and `uv run researchkit materials
<project>` archives an earlier run. Sources land in `projects/<run>/materials/`
as markdown with an `index.json` manifest; scanned or encrypted PDFs stay
link-only.

## Remote access over MCP

Run research on the machine with the CLI subscriptions and drive it from
anywhere else. The server speaks stdio by default, or Streamable HTTP.

> [!WARNING]
> **There is no authentication.** Anyone who can reach the port can start runs
> that spend your subscription quota. It binds `127.0.0.1` unless you pass
> `--host`; use a private tunnel, not a public bind.

```bash
uv run researchkit-mcp --http --port 8765                  # research machine, loopback only
ssh -N -L 8765:127.0.0.1:8765 you@research-machine         # client machine
claude mcp add --transport http researchkit http://127.0.0.1:8765/mcp
```

| Tool                                                     | What it does                                               |
| -------------------------------------------------------- | ---------------------------------------------------------- |
| `explore_start(topic, days, materials)`                  | Starts a boosted subscription-only run, returns a `run_id` |
| `explore_status(run_id)` / `cancel_run(run_id)`          | Poll status and stage; stop a run, keeping what landed     |
| `explore_report(run_id)`                                 | The super-summary once it is done                          |
| `research(topic, days, providers, preset)`               | One plain run, blocking (1–5 min)                          |
| `list_research_projects()` / `get_research_report(name)` | Read the archive on that machine                           |
| `get_research_artifact(name, artifact, note)`            | `article`, `skill`, `brain`, `claims` or `materials`       |

Explore is start, poll, read because a run outlasts a tool call. `Host` and
`Origin` are validated: a tunnel or LAN hostname needs `--allow-host name:port`.
The `explore-remote` skill in this repository wraps all of it; it is not
published with the others.

## Runaway protection

Every run holds one slot while it collects, so no mix of terminals, web-UI
requests and scripts puts more than the cap on the wire at once.
`uv run researchkit runs` shows what is collecting now.

The cap is `RESEARCHKIT_MAX_CONCURRENT_RUNS` (default 10, `0` disables it); a
boosted run takes one slot per sub-query. At the limit a run waits up to 300 s,
then fails with `TooManyConcurrentRuns`. A researchkit started inside a
coding-agent CLI it spawned is refused.

## Mine the cited repositories

GitHub repositories are primary artifacts: researchkit counts every repo the
run cited or mentioned (sources, answer text, web-UI reports, skills.sh skill
pages) and clones the 20 most-mentioned, code and documentation only. A Claude
Code agent that can read the clone, and nothing else, goes through its whole
code for what it teaches about the topic. Then the clone is deleted, always.

What stays is a compact knowledge bank, every lesson with the files it was read
in: a "Lessons from the code" section in `report.md`, all of them in
`lessons.md`, and one page per repo, `repos/<owner>-<name>.md` (lessons, README,
docs, public surface, every `SKILL.md`), which goes to the run's brain.

`--no-repos` skips it, `--keep-clones` keeps the trees and
`RESEARCHKIT_REPO_LESSONS=0` leaves out the agents. For a finished run:
`uv run researchkit repos <project>`, then `republish` puts it in the report.

## Resume an interrupted run

A run saves what it has at every step: each provider's answer the moment it
lands (`projects/<run>/partial/`), the finished search, every page and repository
it has read, and each answer behind the Landscape. `uv run researchkit run
<project>` goes on from there, for a boosted run with the parts that have no
result yet; `--no-resume` starts a single run over. The web page has a **Resume**
button for the same.

One project is never run twice at once, whether from the page or a terminal. When
all ten run slots are busy, a part of a boosted run waits for its turn.

## Build a brain from your research

| Kind                | What it is                                                                                                                                                 |
| ------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------- |
| The run's own brain | `projects/<run>/brain/`, built when [brainkit](https://github.com/Paldom/brainkit) is installed                                                            |
| A shared brain      | Many runs feed one brain; a run with `--brain` starts from what it already knows                                                                           |
| Where it lives      | A brainkit [workspace](https://github.com/Paldom/brainkit/blob/main/docs/workspace.md) in `~/brains/<name>`; `--brain` takes any workspace by name or path |

```bash
uv run researchkit brain create team-notes          # in ~/brains/team-notes
uv run researchkit "your topic" --brain team-notes  # research, then ingest into it
uv run researchkit brain add team-notes projects/<earlier-run>
```

The web UI, the HTTP API and the MCP server take the same names. By hand:
`brainkit --workspace <name> ingest projects/<run>`. Older brains in
`~/.researchkit/brains` still answer to their names; to move one:

```bash
mkdir -p ~/brains/<name> && mv ~/.researchkit/brains/<name> ~/brains/<name>/brain
brainkit setup <name>       # run it in the project's repository; adopts brain/ untouched
```

## Plugins

Providers and site connectors are plugins, and an installed one behaves like a
built-in: install the package, set the key it declares, done.

```bash
uv add "researchkit-plugin-example @ git+ssh://git@github.com/you/researchkit-plugin-example@v0.1.0"
echo 'EXAMPLE_API_KEY=…' >> .env
uv run researchkit plugins # → researchkit-plugin-example 0.1.0 [active]
```

A plugin is Python in your process: no sandbox, installing it is the trust
decision. `RESEARCHKIT_NO_PLUGINS=1` is the kill switch.

<details>
<summary><b>Writing a plugin</b></summary>

```toml
# pyproject.toml: depend on "researchkit", then declare the entry point
[project.entry-points."researchkit.plugins"]
example = "researchkit_plugin_example.plugin:MANIFEST"
```

```python
from researchkit.plugin_api import (
    BaseSiteConnector, ConnectorSpec, PluginManifest, SiteItem,
)

class ExampleConnector(BaseSiteConnector):
    site_name = "example"
    def search(self, query, published_after, limit):
        return [SiteItem(site="example", query=query, title="…", url="…",
                         content="full text here", content_kind="article")]

MANIFEST = PluginManifest(
    api_version=1,
    connectors=(ConnectorSpec("example", lambda ctx: ExampleConnector(),
                              requires_env=("EXAMPLE_API_KEY",)),),
)
```

Import only `researchkit.plugin_api`; everything else is private. Developing
against a researchkit checkout: never `uv add` a plugin inside this repo;
install it with `uv pip install --python .venv/bin/python -e ../your-plugin`
and run with `uv run --no-sync`.

</details>

## From research to a public skill

researchkit works alone. With its two siblings it covers the way from a question
to a skill others can install: **researchkit** digs,
[brainkit](https://github.com/Paldom/brainkit) remembers,
[skillskit](https://github.com/Paldom/skillskit) packages.

Grow a memory with `--brain <name>` or `brainkit ingest <run>`; ship a skill
with skillskit's `/skill-from-research <run>`.

## Limitations

- **Runs take minutes and spend credits** across providers. For a quick answer,
  one search tool is the better choice.
- **The servers are unauthenticated by default.** Both bind `127.0.0.1`; the MCP
  server over HTTP has no authentication at all, so use a private tunnel.
- **A citation is provenance, not truth.** `verify` labels each claim against
  its archived source; nothing checks the source itself.

## Documentation

[Research pack](docs/research-pack.md): the contract of a run's folder ·
[models.yaml guide](docs/models-guide.md): model specs, presets, effort levels ·
[Changelog](CHANGELOG.md) · [Security](SECURITY.md)

## Contributing

```bash
uv sync --all-extras && uv run pre-commit install
uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest --cov -q
```

Development starts with [CONTRIBUTING.md](CONTRIBUTING.md); the conventions for
agent-assisted work are in [AGENTS.md](AGENTS.md).

## License

MIT. See [LICENSE](LICENSE).
