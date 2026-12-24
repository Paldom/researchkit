"""The publication stage: one breadth-first report, a lead, an article.

PLAN 2.4-2.11. Replaces four independent writers that restated the same
answer under the same headings (14-21k-word report.md). Order:

1. Evidence: numbered sources and archived passages (:mod:`.evidence`).
2. Body: one writer, H2 finding sections from per-section passages.
3. Lead + article, in parallel, both from the finished body: the TL;DR and
   "In brief" (written last, STORM's lead-last), and the article as a second
   render of the same cited claims.
4. Citations renumbered in code, claims extracted, integrity gate
   (:mod:`.citations`).

All writers run on the preset's Claude writer model through the existing
Claude Code transport (tool lockdown, budget, quota stop). Quality is never
traded for speed (principle 8).
"""

from __future__ import annotations

import contextlib
import contextvars
import dataclasses
import hashlib
import json
import logging
import re
import shutil
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from researchkit.citations import (
    CitedDocuments,
    Issue,
    check_publication,
    extract_claims,
    native_spans,
    renumber,
)
from researchkit.entities import (
    LANDSCAPE_FILE,
    REPORT_TOP,
    Entity,
    build_ledger,
    insert_landscape,
    landscape_markdown,
    named_in,
)
from researchkit.evidence import (
    Evidence,
    EvidenceSource,
    load_evidence,
    plan_sections,
    select_passages,
)
from researchkit.final_summary import ArticleGenerator, ClaudeFinalSummaryGenerator
from researchkit.prompts import (
    get_article_from_report_user_prompt,
    get_article_system_prompt,
    get_report_body_system_prompt,
    get_report_body_user_prompt,
    get_report_lead_system_prompt,
    get_report_lead_user_prompt,
)
from researchkit.repo_lessons import (
    LESSONS_FILE,
    REPORT_LESSONS,
    lessons_markdown,
    load_lessons,
)
from researchkit.safe_io import atomic_write_text, safe_point
from researchkit.urls import canonical_url

if TYPE_CHECKING:
    from researchkit.aggregator import InsightBundle
    from researchkit.system_config import EffectiveModels

logger = logging.getLogger(__name__)

_LINK = re.compile(r"\]\((https?://[^\s)]+)\)")


class _Writer(ClaudeFinalSummaryGenerator):
    """A Claude Code writer with a fixed system prompt (shared transport)."""

    def __init__(
        self, system_prompt: str, *, model: str, max_budget: float, stage: str
    ) -> None:
        super().__init__(model=model, max_budget=max_budget)
        self._system = system_prompt
        self.stage_name = stage
        self.display_name = stage.replace("_", " ")

    def get_system_prompt(self) -> str:
        return self._system

    def write(self, user_prompt: str) -> str | None:
        text = self._run_claude(user_prompt)
        return _strip_fence(text) if text else None


def _strip_fence(text: str) -> str:
    """Drop a ```markdown fence a writer wrapped its answer in."""
    t = text.strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-z]*\n", "", t)
        t = re.sub(r"\n```\s*$", "", t)
    return t.strip()


@dataclass
class Publication:
    """Everything the publication stage produced."""

    report_markdown: str
    article_markdown: str | None
    evidence_markdown: str
    providers_markdown: str
    lead: str | None
    body: str | None
    sources: list[EvidenceSource]
    claims: list[dict[str, Any]] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)
    # /deslop + figure pass on the article (article_finish).
    finishing: dict[str, Any] = field(default_factory=dict)
    # The entity ledger behind the Landscape section (entities.py).
    landscape: dict[str, Any] = field(default_factory=dict)

    @property
    def hard_issues(self) -> list[Issue]:
        return [i for i in self.issues if i.hard]

    def summary(self) -> dict[str, Any]:
        """The ``publication`` block of result.json."""
        return {
            "version": 2,
            "sources_cited": len(self.sources),
            "claims": len(self.claims),
            "hard_issues": [i.to_dict() for i in self.hard_issues],
            "advisories": sum(1 for i in self.issues if not i.hard),
            "errors": self.errors,
            "article_finishing": self.finishing,
            "landscape": self.landscape,
            "lead_written": self.lead is not None,
            "body_written": self.body is not None,
        }


def _claude_slot(em: EffectiveModels | None, slot: str = "") -> tuple[str, float]:
    """Model and budget of a Claude slot spec; "" = the ``claude`` slot."""
    if em is not None and slot:
        em = dataclasses.replace(em, claude=slot)
    base = ArticleGenerator.from_effective_models(em)
    return base.model, base.max_budget


def _bulk(em: EffectiveModels | None) -> tuple[str, float]:
    """Model and budget of the calls that scale with the archive (entity
    ledger, verify batches): the ``ledger`` slot, else the ``claude`` slot."""
    return _claude_slot(em, em.ledger if em is not None else "")


def _writers(em: EffectiveModels | None) -> tuple[str, float]:
    """Model and budget of the preset's writers: the ``writer`` slot, else
    the ``claude`` slot."""
    return _claude_slot(em, em.writer if em is not None else "")


def _sources_md(sources: list[EvidenceSource]) -> str:
    lines = ["## Sources", ""]
    for s in sources:
        label = _clean_title(s.title, s.url)
        note = "" if s.archived else " *(not archived)*"
        dated = f" · {s.published}" if s.published else ""
        lines.append(f"{s.n}. [{label}]({s.url}){dated}{note}")
    return "\n".join(lines)


_PROVIDER_FINDINGS_WORDS = 14000
_MOJIBAKE = re.compile(r"[ÃÂâ€]{2,}")


def _provider_findings(bundle: InsightBundle) -> str:
    """Each successful provider's own report, capped: the decisive numbers the
    cross-source analysis compressed away live here (blind A/B finding)."""
    ok = [r for r in bundle.provider_results if r.is_success and r.raw_text]
    if not ok:
        return ""
    per = max(_PROVIDER_FINDINGS_WORDS // len(ok), 1500)
    parts: list[str] = []
    for r in ok:
        words = r.raw_text.split()
        text = " ".join(words[:per]) + (" …" if len(words) > per else "")
        parts.append(f"### Findings set {len(parts) + 1}\n{text}")
    return "\n\n".join(parts)


def _clean_title(title: str, url: str) -> str:
    """A readable source label: scraped junk (a whole tweet, a ToS page in
    another language, mojibake, stray brackets) falls back to host + path."""
    t = " ".join((title or "").replace("[", "").replace("]", "").split())
    if (
        not t
        or len(t) > 140
        or _MOJIBAKE.search(t)
        or t.lower().startswith(("http", "www."))
    ):
        from urllib.parse import urlsplit

        try:
            parts = urlsplit(url)
            t = (parts.netloc.removeprefix("www.") + parts.path.rstrip("/"))[:100]
        except ValueError:
            t = url[:100]
    return t


def _title(topic: str) -> str:
    """The report's H1: the topic, or its first sentence when the topic is a
    long research brief (a reader's first stop must not be a 200-word prompt)."""
    text = topic.strip()
    if "research question:" in text.lower():
        text = text[
            text.lower().index("research question:") + len("research question:") :
        ]
    text = " ".join(text.split())
    if len(text) <= 120:
        return text
    first = re.split(r"(?<=[.?!])\s+", text)[0]
    return first if len(first) <= 140 else first[:137].rstrip() + "…"


def _fallback_lead(body: str) -> str:
    """Deterministic lead when the lead writer fails: each section's first sentence."""
    bullets = []
    for m in re.finditer(r"^##\s+(.+?)\s*\n+(.+?)(?:\n\n|$)", body, re.M | re.S):
        heading = m.group(1).strip()
        if heading.lower().startswith("what the sources did not answer"):
            continue
        first = re.split(r"(?<=[.!?])\s+", m.group(2).strip())[0]
        bullets.append(f"- **{heading}**: {first}")
    tldr = bullets[0].split(": ", 1)[-1] if bullets else ""
    return f"## TL;DR\n\n{tldr}\n\n## In brief\n\n" + "\n".join(bullets)


def _article_link_issues(article: str, evidence: Evidence) -> list[Issue]:
    known = {s.url for s in evidence.sources}
    return [
        Issue(True, "article_off_list_url", url[:200])
        for url in sorted({canonical_url(u) for u in _LINK.findall(article)})
        if url not in known
    ]


def render_failure_article(topic: str, run_status: dict[str, Any]) -> str:
    """An honest article when research produced nothing citable (no LLM)."""
    slots = run_status.get("slots", {})
    lines = [
        f"# Research on “{topic}” did not produce citable findings",
        "",
        "This run could not establish findings with sources, so there is no "
        "article to publish. What happened:",
        "",
    ]
    lines += [f"- {reason}" for reason in run_status.get("reasons", [])]
    if slots:
        lines += ["", "Per research slot:", ""]
        lines += [f"- {name}: {state}" for name, state in sorted(slots.items())]
    lines += [
        "",
        "Re-run after the failing slots recover (`researchkit doctor --probe` "
        "shows quota and login state per harness).",
    ]
    return "\n".join(lines)


def _excerpt(text: str, words: int = 250) -> str:
    parts = (text or "").split()
    return " ".join(parts[:words]) + (" …" if len(parts) > words else "")


def _providers_md(bundle: InsightBundle) -> str:
    lines = ["# Per-provider summaries", ""]
    for r in bundle.provider_results:
        lines.append(f"## {r.provider} — {r.slot_state}")
        # Summaries exist only when site research ran; otherwise the slot's
        # own answer, trimmed, is the appendix (no extra model call).
        summary = bundle.individual_summaries.get(r.provider) or _excerpt(r.raw_text)
        if summary:
            lines += ["", summary.strip()]
        elif r.error:
            lines += ["", f"*{r.error[:300]}*"]
        lines.append("")
    return "\n".join(lines)


def _run_parallel(jobs: dict[str, Callable[[], str | None]]) -> dict[str, str | None]:
    with ThreadPoolExecutor(max_workers=max(1, len(jobs))) as pool:
        futures = {
            name: pool.submit(contextvars.copy_context().run, fn)
            for name, fn in jobs.items()
        }
        out: dict[str, str | None] = {}
        for name, fut in futures.items():
            try:
                out[name] = fut.result()
            except Exception as e:  # a writer failure degrades, never raises
                logger.warning(
                    f"{name} writer failed: {e}", extra={"stage": f"{name}_error"}
                )
                out[name] = None
        return out


def _ledger(
    topic: str,
    evidence: Evidence,
    provider_texts: list[str],
    model: str,
    budget: float,
    cache: Path | None = None,
) -> tuple[list[Entity], list[str], str | None]:
    """The entity ledger (entities, unverified names), or an empty one and
    the reason; never raises. Answers are kept in ``cache`` as they come: it
    takes about 70 calls, and a run stopped at the 60th resumes there."""

    def write(system: str, user: str) -> str | None:
        key = hashlib.sha256(f"{model}\0{system}\0{user}".encode()).hexdigest()[:32]
        saved = cache / f"{key}.txt" if cache is not None else None
        if saved is not None and saved.is_file():
            return saved.read_text(encoding="utf-8")
        text = _Writer(system, model=model, max_budget=budget, stage="entities").write(
            user
        )
        if text and saved is not None:
            saved.parent.mkdir(exist_ok=True)
            atomic_write_text(saved, text)
        return text

    try:
        return *build_ledger(
            topic, evidence, write, provider_texts=provider_texts
        ), None
    except Exception as e:
        return [], [], str(e)[:300]


# Body and ledger of a pass whose later writers failed (see publish()).
_STATE_FILE = "publish_state.json"
_LEDGER_CACHE = "publish_ledger"  # the ledger's answers, until a pass finishes


def _kept_stage(
    project_dir: Path | None, key: str
) -> tuple[str, list[Entity], list[str]] | None:
    """The body and ledger an unfinished pass left for the same evidence."""
    if project_dir is None:
        return None
    try:
        state = json.loads((project_dir / _STATE_FILE).read_text(encoding="utf-8"))
        if state["key"] != key:
            return None
        return (
            str(state["body"]),
            [Entity(**e) for e in state["entities"]],
            [str(u) for u in state["unverified"]],
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None


def publish(
    *,
    topic: str,
    days: int,
    bundle: InsightBundle,
    project_dir: Path | None,
    effective_models: EffectiveModels | None,
    run_id: str,
    emit: Callable[[dict[str, Any]], None] = lambda evt: None,
    repo_cards: list[str] | None = None,
    prior: list[tuple[str, str, str]] | None = None,
) -> Publication:
    """Write and check the report and article from the run's evidence."""
    payload = bundle.to_dict()
    evidence = load_evidence(project_dir, payload, prior)
    sections = plan_sections(bundle.meta_summary)
    picks = select_passages(sections, evidence)
    by_n = evidence.by_n()
    model, budget = _writers(effective_models)
    errors: dict[str, str] = {}

    packets = [
        (
            heading,
            orientation,
            [(p.n, by_n[p.n].title, p.text) for p in picks.get(heading, [])],
        )
        for heading, orientation in sections
    ]
    source_rows = [
        (
            s.n,
            _clean_title(s.title, s.url)
            + (f" (published {s.published})" if s.published else "")
            + (f" (same text as [{s.copy_of}])" if s.copy_of else ""),
            s.url,
            s.archived,
        )
        for s in evidence.sources
    ]
    state_key = hashlib.sha256(
        "\n".join(
            [topic, bundle.meta_summary, *(s.url for s in evidence.sources)]
        ).encode()
    ).hexdigest()
    kept = _kept_stage(project_dir, state_key)
    lessons = load_lessons(project_dir) if project_dir is not None else []
    emit(
        {
            "stage": "report_body",
            "message": "Reusing the report body and entity ledger of the last, "
            "unfinished pass"
            if kept
            else f"Writing report body ({len(sections)} sections)"
            " and the entity ledger",
        }
    )
    if kept:
        body, entities, unverified = kept
        body_written = True
        narrative_names = named_in(body, entities)
    else:
        # The ledger reads only the archive, so it runs beside the body writer.
        ledger_model, ledger_budget = _bulk(effective_models)
        ledger_pool = ThreadPoolExecutor(max_workers=1)
        ledger_job = ledger_pool.submit(
            contextvars.copy_context().run,
            _ledger,
            topic,
            evidence,
            [r.raw_text for r in bundle.provider_results if r.is_success],
            ledger_model,
            ledger_budget,
            project_dir / _LEDGER_CACHE if project_dir is not None else None,
        )
        body_writer = _Writer(
            get_report_body_system_prompt(),
            model=model,
            max_budget=budget,
            stage="report_body",
        )
        written = body_writer.write(
            get_report_body_user_prompt(
                topic,
                days,
                bundle.meta_summary,
                packets,
                source_rows,
                provider_findings=_provider_findings(bundle),
                repo_cards="\n\n".join(repo_cards or []),
            )
        )
        if written is None:
            errors["report_body"] = body_writer.last_error or "no output"
            # The analysis is cited and still the best available body; say so.
            body = (
                "> The report writer failed; this is the cross-source analysis "
                f"the report would have been written from.\n\n{bundle.meta_summary.strip()}"
            )
            body_written = False
        else:
            body, body_written = written, True
        entities, unverified, ledger_error = ledger_job.result()
        ledger_pool.shutdown()
        if ledger_error:
            errors["landscape"] = ledger_error
        narrative_names = named_in(body, entities)
        if body_written:
            body = insert_landscape(
                body, landscape_markdown(entities, unverified, top=REPORT_TOP)
            )
            # After the Landscape: what the cited repositories' code teaches.
            body = insert_landscape(
                body,
                lessons_markdown(
                    lessons,
                    numbers={s.url: s.n for s in evidence.sources},
                    top=REPORT_LESSONS,
                ),
            )
        if body_written and not ledger_error and project_dir is not None:
            # The two expensive stages (the ledger is a call per 15,000
            # words of archive). Kept until a pass finishes, so one that
            # dies at the lead or the article resumes from here.
            atomic_write_text(
                project_dir / _STATE_FILE,
                json.dumps(
                    {
                        "key": state_key,
                        "body": body,
                        "entities": [asdict(e) for e in entities],
                        "unverified": unverified,
                    }
                ),
            )
            safe_point()
    if project_dir is not None:  # the complete ledger, or no stale one
        full = landscape_markdown(
            entities, unverified, urls={s.n: s.url for s in evidence.sources}
        )
        if full:
            atomic_write_text(project_dir / LANDSCAPE_FILE, full + "\n")
        else:
            (project_dir / LANDSCAPE_FILE).unlink(missing_ok=True)
        if lessons:
            bank = lessons_markdown(lessons)
            atomic_write_text(project_dir / LESSONS_FILE, bank + "\n")
    emit(
        {
            "stage": "report_body_done",
            "message": "Report body written" if body_written else "Report body skipped",
        }
    )

    lead_writer = _Writer(
        get_report_lead_system_prompt(),
        model=model,
        max_budget=budget,
        stage="report_lead",
    )
    article_writer = _Writer(
        get_article_system_prompt(), model=model, max_budget=budget, stage="article"
    )
    article_sources = [
        (s.n, _clean_title(s.title, s.url), s.url) for s in evidence.sources
    ]
    emit({"stage": "report_lead", "message": "Writing lead and article"})
    outputs = _run_parallel(
        {
            "lead": lambda: lead_writer.write(get_report_lead_user_prompt(topic, body)),
            "article": lambda: article_writer.write(
                get_article_from_report_user_prompt(
                    topic, days, body, article_sources, analysis=bundle.meta_summary
                )
            ),
        }
    )
    lead = outputs.get("lead")
    if lead is None:
        errors["report_lead"] = lead_writer.last_error or "no output"
    article = outputs.get("article")
    if article is None:
        errors["article"] = article_writer.last_error or "no output"
    emit({"stage": "report_lead_done", "message": "Lead and article written"})

    cited: CitedDocuments = renumber([lead or _fallback_lead(body), body], evidence)
    final_lead, final_body = cited.texts
    report_text = f"{final_lead}\n\n{final_body}"
    report_md = "\n\n".join(
        [
            f"# {_title(topic)}",
            report_text,
            _sources_md(cited.sources),
            "---\n\nDetail: [cross-source analysis](evidence.md) · "
            "[per-provider summaries](providers.md) · "
            + (f"[full landscape]({LANDSCAPE_FILE}) · " if entities else "")
            + (f"[every lesson from the code]({LESSONS_FILE}) · " if lessons else "")
            + "raw provider output in `result.json`.",
        ]
    )
    archive_text: dict[str, str] = {}
    prior_text = {canonical_url(u): t for u, _, t in prior or []}
    for src in cited.sources:
        if src.status == "brain" and src.url in prior_text:
            archive_text[src.url] = prior_text[src.url]
    if project_dir is not None:
        for s in cited.sources:
            if s.archived and s.file:
                with contextlib.suppress(OSError):
                    path = project_dir / "materials" / s.file
                    archive_text[s.url] = path.read_text(encoding="utf-8")
    finishing: dict[str, Any] = {}
    if article and project_dir is not None:
        from researchkit import article_finish

        if article_finish.enabled():
            done = article_finish.finish_article(
                article,
                title=_title(topic),
                project_dir=project_dir,
                model=model,
                max_budget=budget,
                emit=emit,
            )
            article = done.markdown
            finishing = {
                "deslopped": done.deslopped,
                "illustrations": done.illustrations,
                "notes": done.notes,
                "lint": done.lint,
            }
    if project_dir is not None and lead is not None and article is not None:
        (project_dir / _STATE_FILE).unlink(missing_ok=True)
        shutil.rmtree(project_dir / _LEDGER_CACHE, ignore_errors=True)
    issues = check_publication({"report.md": report_text}, cited, archive_text)
    if article:
        issues += _article_link_issues(article, evidence)
    claims = extract_claims(
        {"report.md": report_text},
        cited,
        run_id,
        native=native_spans(bundle.provider_results),
    )
    evidence_md = (
        "# Cross-source analysis\n\nThe intermediate synthesis the report was written from.\n\n"
        + (bundle.meta_summary or "")
    )
    return Publication(
        report_markdown=report_md,
        article_markdown=article,
        evidence_markdown=evidence_md,
        providers_markdown=_providers_md(bundle),
        lead=lead,
        body=final_body if body_written else None,
        sources=cited.sources,
        claims=claims,
        issues=issues,
        errors=errors,
        finishing=finishing,
        landscape={
            # ``urls``: the pages behind each row's source numbers, which is
            # what a reader outside this report (brainkit) can follow.
            "entities": [
                asdict(e) | {"urls": [by_n[n].url for n in e.sources if n in by_n]}
                for e in entities
            ],
            "unverified": unverified,
            "named_in_narrative": narrative_names,
        },
    )
