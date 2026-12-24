"""Clone the repositories a run cited, extract what matters, delete the trees.

The GitHub and skills.sh providers cite repositories: primary artifacts, not
articles about artifacts. A cited repo archived as an HTML page is the one
material that loses almost everything worth having — the docs and the code.

So a run's repo citations are shallow-cloned, read from end to end for what
they teach (:mod:`researchkit.repo_lessons`), and harvested into one
``projects/<run>/repos/<slug>.md`` per repo: lessons, package manifest,
documentation, public surface, directory shape. The clone itself lives in a
temporary folder and is **always deleted**, also when it was cut off or its
extract could not be written: a source tree is the bulkiest thing a research
pack can carry (138 leftovers held 9.6 GB on 2026-12-24) and the least
re-readable months later. ``keep_clones=True`` moves it into ``repos/``.

Cheap by construction: ``--depth 1``, no history, only code and documentation
(media, data and binaries made big repositories time out), per-file and
per-repo harvest budgets, and a hard cap on how many repos a run may clone.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from researchkit.repo_lessons import load_lessons, repo_page_lines, save_lessons
from researchkit.safe_io import carry_context, run_subprocess

logger = logging.getLogger(__name__)

__all__ = ["ClonedRepo", "clone_cited_repos", "extract_repo_urls"]

# Reads one clone: (tree, slug, seconds left) -> what it teaches, or None.
Study = Callable[[Path, str, float], dict[str, Any] | None]

# owner/name from a github.com URL, rejecting the non-repo namespaces.
_GITHUB_RE = re.compile(
    r"^https?://(?:www\.)?github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?/?(?:[#?].*)?$",
    re.IGNORECASE,
)
_NOT_REPOS = frozenset(
    {
        "features",
        "topics",
        "collections",
        "sponsors",
        "marketplace",
        "orgs",
        "settings",
        "about",
        "pricing",
        "explore",
        "login",
        "apps",
    }
)
_MAX_REPOS = 10
_CLONE_TIMEOUT_S = 180.0
_README_LEAD_CHARS = 1200

# What a clone checks out: files a reader can read. Everything else (video,
# images, archives, datasets, models) is what made clones time out: all 138
# clones left behind by 2026-12-24 had been killed mid-download, so the
# biggest repositories were the ones never read. With this list the same
# repositories take 1-22 s.
_READABLE_TYPES = (
    "md mdx mdc rst txt adoc org py pyi ts tsx mts cts js jsx mjs cjs rs go "
    "java kt kts gradle swift scala rb php c h cc cpp hpp cs m mm sh bash "
    "zsh fish ps1 lua r jl ex exs erl hs ml clj dart zig nim sql graphql "
    "proto tf hcl vue svelte astro html css scss toml yaml yml cfg ini tmpl "
    "j2 jinja prompt"
)
_READABLE = (
    *(f"*.{ext}" for ext in _READABLE_TYPES.split()),
    "package.json",
    "plugin.json",
    "marketplace.json",
    "manifest.json",
    "composer.json",
    "tsconfig.json",
    "settings.json",
    "hooks.json",
    "evals.json",
    ".mcp.json",
    "pom.xml",
    "go.mod",
    "Gemfile",
    "Dockerfile",
    "Makefile",
    "[Jj]ustfile",
    # Vendored and built code. "!node_modules/" alone excludes nothing here.
    *(
        f"!**/{name}/**"
        for name in ("node_modules", "vendor", "third_party", "dist", "build", "target")
    ),
)

# Harvest budgets. A clone is deleted after extraction, so whatever is not
# captured here is gone — but an unbounded dump would bloat the pack and drown
# the summarizer. These caps are what a reader (human or agent) can actually
# use: the docs in full-ish, the shape of the code, not the code itself.
_README_CHARS = 150_000  # the repo's own README: for a curated list, all of it
_DOC_FILE_CHARS = 20_000  # per other doc file
_DOC_TOTAL_CHARS = 60_000  # across the other docs of one repo
_MAX_DOC_FILES = 12
_MAX_API_LINES = 120
_MAX_TREE_ENTRIES = 60
_MANIFESTS = (
    "pyproject.toml",
    "package.json",
    "Cargo.toml",
    "go.mod",
    "pom.xml",
    "Gemfile",
    "composer.json",
)
# Public-surface declarations, per language family. Deliberately regex, not an
# AST parse: it must work on every language in a cited repo, and being
# approximate about a signature list is fine when the source is one click away.
_API_PATTERNS = (
    re.compile(r"^\s*(?:async\s+)?def\s+([a-zA-Z_]\w*)\s*\(", re.MULTILINE),
    re.compile(r"^\s*class\s+([a-zA-Z_]\w*)", re.MULTILINE),
    re.compile(
        r"^\s*export\s+(?:async\s+)?(?:function|class|const|interface|type)\s+"
        r"([a-zA-Z_$][\w$]*)",
        re.MULTILINE,
    ),
    re.compile(r"^\s*(?:pub\s+)?fn\s+([a-zA-Z_]\w*)", re.MULTILINE),
    re.compile(r"^\s*func\s+(?:\([^)]*\)\s*)?([A-Z]\w*)", re.MULTILINE),
)
_CODE_SUFFIXES = frozenset(
    {".py", ".ts", ".tsx", ".js", ".jsx", ".rs", ".go", ".java", ".rb", ".php"}
)
# Tests still count toward the structure — "this repo is tested" is a fact
# worth keeping — but they are not the public surface and their fixture
# READMEs are not the documentation. On psf/requests, harvesting them filled
# the entire API budget with conftest helpers and pushed the real docs out.
_TEST_PARTS = frozenset(
    {"tests", "test", "spec", "specs", "__tests__", "e2e", "testdata"}
)
_SKIP_DIRS = frozenset(
    {
        ".git",
        "node_modules",
        "dist",
        "build",
        "vendor",
        "target",
        "__pycache__",
        ".venv",
        "venv",
        "test-fixtures",
        "fixtures",
    }
)


@dataclass
class ClonedRepo:
    """One cloned repository and the facts worth summarizing."""

    slug: str
    url: str
    path: Path | None = None
    files: int = 0
    languages: list[str] = field(default_factory=list)
    readme_lead: str = ""
    error: str | None = None
    # Harvested before the clone is deleted. Once the tree is gone this is all
    # that is left of the repo, so it is what the pack and the summarizer read.
    manifest: str = ""  # name/description/deps, from pyproject/package.json/...
    docs: list[tuple[str, str]] = field(default_factory=list)  # (path, text)
    api: list[str] = field(default_factory=list)  # public declarations
    tree: list[str] = field(default_factory=list)  # notable paths
    skills: list[str] = field(default_factory=list)  # "name (path): description"
    # What its code teaches (repo_lessons.study_repo); None = not studied.
    study: dict[str, Any] | None = None
    extract_file: str = ""  # the written <slug>.md, relative to repos/
    deleted: bool = False

    @property
    def ok(self) -> bool:
        # Extraction, not the tree, is what "ok" means once clones are
        # transient: a deleted clone with harvested docs is a success.
        return self.error is None and bool(self.path or self.docs or self.study)


_ANY_GITHUB = re.compile(r"https?://(?:www\.)?github\.com/[^\s)\]\"'<>`\\|]+", re.I)
# skills.sh/<owner>/<repo>/<skill> is the GitHub repo <owner>/<repo>.
_SKILLS_SH = re.compile(
    r"https?://(?:www\.)?skills\.sh/([\w.-]+)/([\w.-]+)/[\w.-]", re.I
)
_SKILLS_SH_PAGES = frozenset({"api", "docs", "audits"})


def extract_repo_urls(result: dict[str, Any]) -> list[str]:
    """Distinct ``owner/name`` GitHub repos a run cited or mentioned.

    Every github.com link anywhere in the result counts (sources, answer
    text, plugin items such as web-UI deep research), and so does every
    skills.sh skill page, which names its GitHub repo. Deep-links
    (``/issues/3``, ``/blob/main/x.py``) collapse to their repo. Most-mentioned
    first, so a clone cap keeps the repos the research leaned on.
    """
    text = json.dumps(result, ensure_ascii=False)
    slugs = [_repo_slug(m.group(0).rstrip(".,;:")) for m in _ANY_GITHUB.finditer(text)]
    slugs += [
        f"{m.group(1)}/{m.group(2)}"
        for m in _SKILLS_SH.finditer(text)
        if m.group(1).lower() not in _SKILLS_SH_PAGES
    ]
    counts: Counter[str] = Counter()
    first: dict[str, str] = {}  # case-folded slug -> its first spelling
    for slug in slugs:
        if slug:
            first.setdefault(slug.lower(), slug)
            counts[slug.lower()] += 1
    ranked = sorted(first, key=lambda k: -counts[k])  # stable: ties keep order
    return [f"https://github.com/{first[k]}" for k in ranked]


def _repo_slug(url: str) -> str | None:
    """``owner/name`` for a GitHub URL at any depth, else None."""
    match = _GITHUB_RE.match(url.strip())
    if not match:
        # Deep link: keep the first two path segments.
        deep = re.match(
            r"^https?://(?:www\.)?github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?/.+",
            url.strip(),
            re.IGNORECASE,
        )
        if not deep:
            return None
        owner, name = deep.group(1), deep.group(2)
    else:
        owner, name = match.group(1), match.group(2)
    if owner.lower() in _NOT_REPOS or not name or name.startswith("."):
        return None
    return f"{owner}/{name}"


def _git_env() -> dict[str, str]:
    """The environment without the repository a calling git hook points at.

    Under a hook ``GIT_DIR`` and its kin win over ``-C`` and over the folder
    git is given: a clone would then work on the caller's own repository.
    """
    inherited = {
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_COMMON_DIR",
        "GIT_OBJECT_DIRECTORY",
        "GIT_PREFIX",
    }
    return {k: v for k, v in os.environ.items() if k not in inherited}


def _clone(url: str, dest: Path, timeout_s: float = _CLONE_TIMEOUT_S) -> None:
    """Shallow-clone ``url`` into ``dest``; raises on failure.

    Through ``run_subprocess`` so a timeout kills git's whole process group —
    ``git clone`` spawns helpers (git-remote-https, credential helpers) that a
    plain ``subprocess.run`` timeout leaves behind, still holding the network.

    Only :data:`_READABLE` files are fetched and checked out. Hardened because
    the tree is untrusted third-party content: submodules are never
    initialized, symlinks become plain files, and smudge/checkout filters are
    disabled so cloning cannot execute repository-supplied code.
    """
    git = ["git", "-c", "core.symlinks=false", "-c", "filter.lfs.smudge="]
    git += ["-c", "filter.lfs.required=false"]
    clone = ["clone", "--depth", "1", "--quiet", "--filter=blob:none"]
    clone += ["--no-checkout", "--no-recurse-submodules", url, str(dest)]
    inside = ["-C", str(dest)]
    deadline = time.monotonic() + timeout_s
    for step in (
        clone,
        [*inside, "sparse-checkout", "set", "--no-cone", *_READABLE],
        [*inside, "checkout", "--quiet"],
    ):
        left = max(0.1, deadline - time.monotonic())
        try:
            proc = run_subprocess([*git, *step], timeout=left, env=_git_env())
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"clone timed out after {int(timeout_s)}s") from None
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "clone failed").strip()
            raise RuntimeError(detail[:200])


def _all_paths(root: Path) -> list[Path]:
    """Every file of the repository, relative to it: also those the clone did
    not check out, so the counts and the directory shape are the real ones."""
    git_dir = root / ".git"
    if git_dir.is_dir():
        cmd = ["git", f"--git-dir={git_dir}", "ls-tree", "-r", "-z", "--name-only"]
        try:
            proc = run_subprocess([*cmd, "HEAD"], timeout=30.0, env=_git_env())
        except subprocess.TimeoutExpired:
            proc = None
        if proc is not None and proc.returncode == 0:
            return [Path(name) for name in proc.stdout.split("\0") if name]
    return [
        p.relative_to(root)
        for p in root.rglob("*")
        if p.is_file() and ".git" not in p.parts
    ]


def _inspect(path: Path) -> tuple[int, list[str], str]:
    """(file count, top extensions, README lead) for a cloned tree."""
    files = _all_paths(path)
    counts: dict[str, int] = {}
    for f in files:
        if f.suffix:
            counts[f.suffix.lower()] = counts.get(f.suffix.lower(), 0) + 1
    languages = [
        ext for ext, _ in sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:5]
    ]
    lead = ""
    for name in ("README.md", "README.rst", "README.txt", "readme.md"):
        candidate = path / name
        if candidate.is_file():
            try:
                lead = candidate.read_text(encoding="utf-8", errors="replace")[
                    :_README_LEAD_CHARS
                ]
            except OSError:
                lead = ""
            break
    return len(files), languages, lead.strip()


def _read_capped(path: Path, cap: int) -> str:
    """Read a text file up to ``cap`` chars; unreadable/binary yields ""."""
    try:
        return path.read_text(encoding="utf-8", errors="replace")[:cap].strip()
    except OSError:
        return ""


def _walk_files(root: Path) -> list[Path]:
    """Every file worth looking at, skipping vendored and build output."""
    out: list[Path] = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if any(part in _SKIP_DIRS for part in path.relative_to(root).parts):
            continue
        out.append(path)
    return out


def _is_test_path(root: Path, path: Path) -> bool:
    """True for anything under a test/fixture directory."""
    return any(
        part.lower() in _TEST_PARTS for part in path.relative_to(root).parts[:-1]
    )


def _harvest_docs(root: Path, files: list[Path]) -> list[tuple[str, str]]:
    """READMEs and docs/, newest-project-first, within the total budget.

    Docs are the highest-value text in a repo — they say what the thing is for
    in the author's own words — so they get the largest share of the budget.
    """

    def rank(path: Path) -> tuple[int, str]:
        rel = path.relative_to(root).as_posix()
        stem = path.stem.lower()
        if stem == "readme" and path.parent == root:
            return (0, rel)
        if stem in ("readme", "skill", "index", "getting-started", "quickstart"):
            return (1, rel)
        if rel.startswith(("docs/", "doc/", "documentation/")):
            return (2, rel)
        return (3, rel)

    candidates = sorted(
        (
            f
            for f in files
            if f.suffix.lower() in (".md", ".rst", ".txt", ".mdx")
            and not _is_test_path(root, f)
        ),
        key=rank,
    )
    docs: list[tuple[str, str]] = []
    total = 0
    for path in candidates[: _MAX_DOC_FILES * 3]:
        if len(docs) >= _MAX_DOC_FILES or total >= _DOC_TOTAL_CHARS:
            break
        front = rank(path)[0] == 0
        cap = min(_DOC_FILE_CHARS, _DOC_TOTAL_CHARS - total)
        text = _read_capped(path, _README_CHARS if front else cap)
        if len(text) < 80:  # link stubs and licence boilerplate carry nothing
            continue
        docs.append((path.relative_to(root).as_posix(), text))
        total += 0 if front else len(text)
    return docs


def _harvest_api(root: Path, files: list[Path]) -> list[str]:
    """A flat list of ``path: name`` public declarations across the tree."""
    api: list[str] = []
    code = [
        f
        for f in files
        if f.suffix.lower() in _CODE_SUFFIXES and not _is_test_path(root, f)
    ]
    # Shallow files first: a package's top level is its front door.
    code.sort(key=lambda f: (len(f.relative_to(root).parts), f.as_posix()))
    for path in code:
        if len(api) >= _MAX_API_LINES:
            break
        text = _read_capped(path, 200_000)
        if not text:
            continue
        rel = path.relative_to(root).as_posix()
        names: list[str] = []
        for pattern in _API_PATTERNS:
            names.extend(pattern.findall(text))
        for name in dict.fromkeys(names):
            if name.startswith("_"):
                continue  # private by convention
            api.append(f"{rel}: {name}")
            if len(api) >= _MAX_API_LINES:
                break
    return api


_MAX_SKILLS = 200
_FRONT_FIELD = re.compile(r"^(name|description):\s*(.+)$", re.MULTILINE)


def _harvest_skills(root: Path, files: list[Path]) -> list[str]:
    """Every agent skill in the repo (``SKILL.md``): name, path, description.

    A skills repo can hold hundreds; the docs budget keeps a dozen in full,
    this keeps the catalogue of all of them.
    """
    skills: list[str] = []
    for path in sorted(f for f in files if f.name.lower() == "skill.md"):
        fields = dict(_FRONT_FIELD.findall(_read_capped(path, 3000)))
        rel = path.relative_to(root).parent.as_posix()
        name = fields.get("name", "").strip("\"' ") or path.parent.name
        desc = fields.get("description", "").strip("\"' ")[:300]
        skills.append(f"{name} ({rel}): {desc}" if desc else f"{name} ({rel})")
        if len(skills) >= _MAX_SKILLS:
            break
    return skills


def _harvest_tree(root: Path) -> list[str]:
    """Directory shape: which folders hold how many files."""
    counts: dict[str, int] = {}
    for path in _all_paths(root):
        parts = path.parts
        if any(part in _SKIP_DIRS for part in parts):
            continue
        key = parts[0] if len(parts) > 1 else "(root)"
        counts[key] = counts.get(key, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)
    return [f"{name}/ ({n} files)" for name, n in ranked[:_MAX_TREE_ENTRIES]]


def harvest_repo(root: Path) -> dict[str, Any]:
    """Extract everything worth keeping from a cloned tree.

    Called while the clone exists; its output is what survives the deletion.
    """
    files = _walk_files(root)
    manifest = ""
    for name in _MANIFESTS:
        candidate = root / name
        if candidate.is_file():
            manifest = f"{name}\n\n{_read_capped(candidate, 4000)}"
            break
    return {
        "manifest": manifest,
        "docs": _harvest_docs(root, files),
        "api": _harvest_api(root, files),
        "tree": _harvest_tree(root),
        "skills": _harvest_skills(root, files),
    }


def render_repo_extract(repo: ClonedRepo) -> str:
    """The per-repo page that replaces the deleted clone.

    Frontmatter matches the materials archive's flat ``key: value`` grammar so
    the same downstream consumers (brainkit) ingest it without special-casing.
    """
    lines = [
        "---",
        f"slug: {repo.slug}",
        f"url: {repo.url}",
        "kind: repo_extract",
        f"files: {repo.files}",
        f"languages: {', '.join(repo.languages)}",
        "---",
        "",
        f"# {repo.slug}",
        "",
        f"Source: {repo.url}",
        "",
        "The clone was deleted after extraction; everything below was read out "
        "of the working tree while it existed.",
        "",
    ]
    if repo.study:
        lines += repo_page_lines(repo.study)
    if repo.manifest:
        lines += ["## Package manifest", "", "```", repo.manifest, "```", ""]
    if repo.tree:
        lines += ["## Structure", ""] + [f"- {entry}" for entry in repo.tree] + [""]
    if repo.api:
        lines += [
            "## Public surface",
            "",
            "Declarations found by pattern, not by parsing — approximate, and "
            "the source is one click away.",
            "",
        ]
        lines += [f"- `{entry}`" for entry in repo.api] + [""]
    if repo.skills:
        lines += ["## Skills", ""] + [f"- {entry}" for entry in repo.skills] + [""]
    for rel, text in repo.docs:
        lines += [f"## {rel}", "", text, ""]
    return "\n".join(lines)


def clone_cited_repos(
    project_path: Path,
    result: dict[str, Any],
    *,
    limit: int = _MAX_REPOS,
    keep_clones: bool = False,
    study: Study | None = None,
) -> list[ClonedRepo]:
    """Read the repos a finished run cited (the ``repos`` command).

    :func:`extract_repos_for_run` with time to spare, plus an index page,
    ``repos/SUMMARY.md``. Never raises: a repo that will not clone (private,
    moved, rate-limited) is recorded with its reason and the rest still land.
    """
    cloned = extract_repos_for_run(
        project_path,
        result,
        limit=limit,
        deadline_s=3600.0,
        per_repo_s=_CLONE_TIMEOUT_S,
        keep_clones=keep_clones,
        study=study,
    )
    if cloned:
        summary = project_path / "repos" / "SUMMARY.md"
        summary.write_text(render_summary(cloned), encoding="utf-8")
    return cloned


# Pipeline enrichment budgets. The report is already paid for by the time this
# runs, so the step is bounded on every axis and never allowed to raise.
# Runs beside the archive download, which takes minutes anyway, so twenty
# depth-1 clones six at a time cost little wall time. A skills run names ~300
# repos; the cap keeps the most-mentioned.
_PIPELINE_MAX_REPOS = 20
_PIPELINE_WORKERS = 8
_PIPELINE_PER_REPO_S = 90.0
_PIPELINE_DEADLINE_S = 180.0
# With a reader per clone (about a minute each, so twenty take 3-5 minutes).
_STUDY_DEADLINE_S = 900.0
# What reaches the final-analysis prompt per repo. The full harvest stays on
# disk: ten repos of documentation would dwarf the providers' own findings,
# which are the primary evidence.
_CARD_DOC_CHARS = 700
_CARD_API_ITEMS = 15
_CARD_LESSONS = 5


def render_repo_card(repo: ClonedRepo) -> str:
    """The compact evidence card the final analysis sees (not the full extract)."""
    doc = " ".join((repo.docs[0][1] if repo.docs else repo.readme_lead).split())
    api = ", ".join(entry.split(": ")[-1] for entry in repo.api[:_CARD_API_ITEMS])
    manifest_line = " ".join(repo.manifest.split())[:200]
    parts = [f"repo: {repo.slug} <{repo.url}>"]
    if manifest_line:
        parts.append(f"manifest: {manifest_line}")
    if repo.study:
        parts.append(f"what: {repo.study['what']} {repo.study['how']}".strip())
        parts += [
            f"lesson: {row['lesson']}" for row in repo.study["lessons"][:_CARD_LESSONS]
        ]
        return "\n".join(parts)
    if repo.tree:
        parts.append(f"structure: {', '.join(repo.tree[:6])}")
    if api:
        parts.append(f"public surface: {api}")
    if repo.skills:
        names = ", ".join(
            entry.split(" (")[0] for entry in repo.skills[:_CARD_API_ITEMS]
        )
        parts.append(f"skills ({len(repo.skills)}): {names}")
    if doc:
        parts.append(f"docs: {doc[:_CARD_DOC_CHARS]}")
    return "\n".join(parts)


def extract_repos_for_run(
    project_path: Path,
    result: dict[str, Any],
    *,
    limit: int = _PIPELINE_MAX_REPOS,
    deadline_s: float = _PIPELINE_DEADLINE_S,
    per_repo_s: float = _PIPELINE_PER_REPO_S,
    workers: int = _PIPELINE_WORKERS,
    keep_clones: bool = False,
    study: Study | None = None,
    reuse: bool = False,
) -> list[ClonedRepo]:
    """Clone, read and harvest cited repos concurrently under a hard deadline.

    ``study`` reads each clone for its lessons before the clone goes; what
    they return is kept in ``repos/lessons.json`` for the report. Returns the
    repos most-mentioned first. ``reuse`` (a resumed run) takes the repos an
    earlier attempt already read from there instead of reading them again.

    Built for the critical path, so the contract is defensive: it never raises,
    never waits much past ``deadline_s`` (a clone is killed at the deadline;
    only a local harvest can run over), and returns only what finished,
    because a paid report must not wait on a slow clone. A run that gets nothing back is a run that reports its findings
    without repository grounding, which is a degraded result, not a failed one.
    """
    urls = extract_repo_urls(result)[: max(0, limit)]
    if not urls:
        return []
    if shutil.which("git") is None:
        logger.warning("git not on PATH — skipping repo extraction")
        return []

    root = project_path / "repos"
    root.mkdir(parents=True, exist_ok=True)
    done: list[ClonedRepo] = []
    done_lock = threading.Lock()
    if reuse and study is not None:
        done = [r for r in _studied_before(project_path) if r.url in urls]

    def keep_lessons() -> None:
        # After every repo: a run stopped half-way keeps what it has read.
        rows = [
            {"slug": r.slug, "url": r.url, **r.study}
            for r in sorted(done, key=lambda r: urls.index(r.url))
            if r.study
        ]
        save_lessons(project_path, rows)

    if study is not None:
        keep_lessons()  # what is reused, or nothing left of an older run
    known = {r.url for r in done}
    deadline_at = time.monotonic() + max(0.0, deadline_s)

    def one(url: str) -> None:
        # Each clone gets at most what is left of the run's deadline, so the
        # pool can be joined: nothing outlives this call or writes into
        # repos/ after it returned (the old shutdown(wait=False) leak).
        left = deadline_at - time.monotonic()
        if left < 1.0:
            return
        reader = None
        if study is not None:

            def reader(tree: Path, slug: str) -> dict[str, Any] | None:
                return study(tree, slug, max(1.0, deadline_at - time.monotonic()))

        entry = _extract_single(root, url, min(per_repo_s, left), keep_clones, reader)
        with done_lock:
            done.append(entry)
            if study is not None:
                keep_lessons()

    with ThreadPoolExecutor(max_workers=max(1, workers)) as executor:
        jobs = [
            executor.submit(carry_context(one), url) for url in urls if url not in known
        ]
    for job in jobs:
        job.result()  # a repo never raises; a stopped run does

    finished = sorted(done, key=lambda r: urls.index(r.url))
    if len(finished) < len(urls):
        logger.warning(
            "repo extraction: %d/%d finished within %.0fs — the report proceeds "
            "with what landed",
            len(finished),
            len(urls),
            deadline_s,
            extra={"stage": "repos_partial"},
        )
    return finished


def _studied_before(project_path: Path) -> list[ClonedRepo]:
    """The repos an earlier attempt at this run read, from their saved pages."""
    out = []
    for row in load_lessons(project_path):
        page = f"{row['slug'].replace('/', '-')}.md"
        if (project_path / "repos" / page).is_file():
            study = {key: row[key] for key in ("what", "how", "lessons")}
            out.append(
                ClonedRepo(
                    slug=row["slug"],
                    url=row["url"],
                    study=study,
                    extract_file=page,
                    deleted=True,
                )
            )
    return out


def _extract_single(
    root: Path,
    url: str,
    clone_timeout_s: float,
    keep_clones: bool,
    study: Callable[[Path, str], dict[str, Any] | None] | None = None,
) -> ClonedRepo:
    """Clone, read, harvest and write the extract; the clone always goes.

    Never raises. The clone lives in a temporary folder, so nothing that goes
    wrong here (a timeout mid-download, a full disk) can leave it in the
    project; ``keep_clones`` moves a complete one to ``repos/``.
    """
    slug = _repo_slug(url) or url
    name = slug.replace("/", "-")
    entry = ClonedRepo(slug=slug, url=url)
    with tempfile.TemporaryDirectory(
        prefix="researchkit-clone-", ignore_cleanup_errors=True
    ) as tmp:
        tree = Path(tmp) / name
        try:
            _clone(url, tree, timeout_s=clone_timeout_s)
            entry.files, entry.languages, entry.readme_lead = _inspect(tree)
        except Exception as e:
            entry.error = " ".join(str(e).split())[:200]
            logger.warning("repo clone failed for %s: %s", slug, entry.error)
            return entry

        try:
            harvested = harvest_repo(tree)
            entry.manifest = harvested["manifest"]
            entry.docs = harvested["docs"]
            entry.api = harvested["api"]
            entry.tree = harvested["tree"]
            entry.skills = harvested["skills"]
        except Exception as e:  # a weird tree must not lose the whole run
            logger.warning("repo harvest failed for %s: %s", slug, e)

        if study is not None:
            if not keep_clones:  # half the bytes, and the reader needs none
                shutil.rmtree(tree / ".git", ignore_errors=True)
            entry.study = study(tree, slug)

        try:
            (root / f"{name}.md").write_text(
                render_repo_extract(entry), encoding="utf-8"
            )
            entry.extract_file = f"{name}.md"
        except OSError as e:
            logger.warning("could not write repo extract for %s: %s", slug, e)

        if keep_clones:
            entry.path = root / name
            if not entry.path.exists():
                shutil.move(tree, entry.path)
    entry.deleted = not keep_clones
    return entry


def render_summary(repos: list[ClonedRepo]) -> str:
    """One markdown page describing every cloned repo."""
    lines = [
        "# Cited repositories",
        "",
        f"{sum(1 for r in repos if r.ok)} of {len(repos)} cited repositories "
        "cloned (shallow, no history).",
        "",
    ]
    for repo in repos:
        lines.append(f"## {repo.slug}")
        lines.append("")
        lines.append(f"- Source: {repo.url}")
        if not repo.ok:
            lines.append(f"- **Not cloned:** {repo.error}")
            lines.append("")
            continue
        if repo.study:
            lines.append(f"- {repo.study['what']}")
            lines.append(f"- Lessons read from its code: {len(repo.study['lessons'])}")
        lines.append(f"- Files: {repo.files}")
        if repo.languages:
            lines.append(f"- Most common file types: {', '.join(repo.languages)}")
        if repo.extract_file:
            lines.append(
                f"- Extracted: [`{repo.extract_file}`]({repo.extract_file}) "
                f"({len(repo.docs)} doc file(s), {len(repo.api)} declarations)"
            )
        if repo.deleted:
            lines.append("- Clone deleted after extraction (the extract is the record)")
        elif repo.path:
            lines.append(f"- Local path: `{repo.path}`")
        if repo.readme_lead:
            lines.append("")
            lines.append("README lead:")
            lines.append("")
            lines.append("> " + repo.readme_lead.replace("\n", "\n> "))
        lines.append("")
    return "\n".join(lines)
