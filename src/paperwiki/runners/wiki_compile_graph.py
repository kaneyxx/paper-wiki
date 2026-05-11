"""``paperwiki.runners.wiki_compile_graph`` — materialise the wiki graph.

Phase 1 task 9.157 of the v0.4.x consensus plan.

Walks ``<vault>/Wiki/{papers,concepts,topics,people}/`` and writes two
sidecar JSONL files into ``<vault>/Wiki/.graph/`` from the wikilinks +
frontmatter ``references:`` lists found in each note. Frontmatter is
the canonical source of truth (D-B); these JSONL files are a derived
*query cache* rebuilt on demand — deleting them loses no information,
only query speed.

The runner is **idempotent**: same vault state ⇒ byte-identical output.
This is enforced via deterministic sort keys at write time and a
no-touch contract for non-dotfile inputs.

Forward-compat per consensus plan iter-2 R12 + Scenario 7: on read of
an existing ``edges.jsonl`` with unknown ``EdgeType`` values (emitted
by a future paperwiki version), the value is preserved verbatim with a
``loguru.warning``. On write, only canonical :class:`EdgeType` enum
members are emitted by Python.

Auto-rebuild per R13 + Scenario 6: ``graph_is_stale`` reports True when
the sidecar is missing OR older than the newest ``*.md`` mtime under
``<vault>/Wiki/``. Callers (notably ``wiki_graph_query``, task 9.159)
should consult this before reading the cache.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any

import aiofiles
import typer
import yaml
from loguru import logger

from paperwiki._internal.logging import configure_runner_logging
from paperwiki.config.layout import WIKI_SUBDIR
from paperwiki.core.errors import PaperWikiError
from paperwiki.core.models import EdgeType

# Typed-subdir layout per D-I. The runner only walks these four
# directories — anything else under ``Wiki/`` (notably the sidecar
# ``.graph/`` directory itself) is skipped to avoid cycles.
TYPED_SUBDIRS: tuple[str, ...] = ("papers", "concepts", "topics", "people")
GRAPH_SUBDIR = ".graph"
EDGES_FILENAME = "edges.jsonl"
CITATIONS_FILENAME = "citations.jsonl"

# Task 9.182 — legacy subdir compat. Maps each pre-v0.4 subdir name to
# the canonical typed-subdir it should be reported as. Currently only
# ``sources/`` (the v0.3.x source-paper layout, lowercase ``s``) is
# tolerated; the strict v0.4.2 end state per D-T is ``Wiki/papers/``
# canonical, with this map dropped in v0.5.0 alongside the
# ``ObsidianReporter`` write-path migration.
LEGACY_SUBDIR_MAP: dict[str, str] = {"sources": "papers"}

# ``[[target]]`` or ``[[target|display]]`` — captures only the target.
_WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]+)?(?:\|[^\]]+)?\]\]")
_FRONTMATTER_RE = re.compile(r"^---\n(.*?)\n---\n", re.DOTALL)

app = typer.Typer(
    add_completion=False,
    help="Materialise <vault>/Wiki/.graph/{edges,citations}.jsonl.",
    no_args_is_help=True,
)


@dataclass(frozen=True, slots=True)
class EdgeRecord:
    """One row of ``edges.jsonl``. ``type`` is ``EdgeType | str`` to keep
    the read side tolerant of unknown values emitted by future versions.

    The optional ``note`` field (Task 9.183) records edge provenance —
    typically ``"frontmatter:<field>"`` for edges harvested from
    typed-list frontmatter (``related_concepts`` / ``topics`` /
    ``people``). Body-wikilink edges leave ``note`` unset; this lets
    downstream wiki-lint flag inconsistencies between body prose and
    frontmatter declarations.
    """

    src: str
    dst: str
    type: EdgeType | str
    weight: float = 1.0
    evidence: str | None = None
    subtype: str | None = None
    note: str | None = None

    def to_jsonable(self) -> dict[str, Any]:
        """Render to a dict whose JSON form is byte-stable across runs."""
        # ``EdgeType`` is a ``StrEnum`` so ``str(...)`` returns the value.
        type_str = self.type.value if isinstance(self.type, EdgeType) else self.type
        return {
            "src": self.src,
            "dst": self.dst,
            "type": type_str,
            "weight": self.weight,
            "evidence": self.evidence,
            "subtype": self.subtype,
            "note": self.note,
        }


@dataclass(frozen=True, slots=True)
class CitationRecord:
    """One row of ``citations.jsonl``. Paper-paper references only."""

    paper: str
    references: tuple[str, ...]

    def to_jsonable(self) -> dict[str, Any]:
        return {"paper": self.paper, "references": list(self.references)}


@dataclass(frozen=True, slots=True)
class CompileGraphResult:
    """Summary returned by :func:`compile_graph`."""

    entity_count: int
    edge_count: int
    citation_count: int
    edges_path: Path
    citations_path: Path


@dataclass(frozen=True, slots=True)
class ParsedEntity:
    """Public read-only view of one parsed wiki note.

    Exposed so the wiki-lint runner (task 9.158) can reuse the
    typed-subdir walker without duplicating the parser.

    ``frontmatter_links`` (Task 9.183) maps each typed-list frontmatter
    field name (``related_concepts`` / ``topics`` / ``people``) to a
    tuple of resolved wikilink targets. Pre-v0.4.2 the graph compiler
    only scanned ``body_wikilinks``; that left frontmatter declarations
    decorative. v0.4.2 closes the contract — these become edges too,
    tagged with ``EdgeRecord.note = "frontmatter:<field>"``.
    """

    entity_id: str
    entity_type: str
    aliases: frozenset[str]
    body_wikilinks: tuple[str, ...]
    frontmatter: dict[str, Any]
    frontmatter_links: dict[str, tuple[str, ...]] = field(default_factory=dict)


def graph_is_stale(vault_path: Path, *, wiki_subdir: str = WIKI_SUBDIR) -> bool:
    """Return True if the graph cache is missing or older than its source.

    Compares the mtime of ``<vault>/<wiki_subdir>/.graph/edges.jsonl`` to
    the newest ``*.md`` mtime under ``<vault>/<wiki_subdir>/``. Used by
    ``wiki_graph_query`` (task 9.159) to decide whether to auto-rebuild
    before answering a query.
    """
    wiki_root = vault_path / wiki_subdir
    edges_path = wiki_root / GRAPH_SUBDIR / EDGES_FILENAME
    if not edges_path.exists():
        return True
    edges_mtime = edges_path.stat().st_mtime
    newest_md_mtime = 0.0
    for subdir in TYPED_SUBDIRS:
        sub = wiki_root / subdir
        if not sub.is_dir():
            continue
        for md in sub.glob("*.md"):
            if md.name.startswith("."):
                continue
            newest_md_mtime = max(newest_md_mtime, md.stat().st_mtime)
    return newest_md_mtime > edges_mtime


def iter_edges_jsonl(path: Path) -> Iterator[EdgeRecord]:
    """Yield :class:`EdgeRecord` rows from an existing edges.jsonl.

    Unknown ``type`` values are preserved verbatim with one
    ``loguru.warning`` per unknown value (per consensus plan iter-2
    R12 / Scenario 7). Idempotent re-emit writes them back unchanged.
    """
    seen_unknown: set[str] = set()
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        type_raw = record.get("type", "")
        try:
            type_value: EdgeType | str = EdgeType(type_raw)
        except ValueError:
            # Forward-compat: preserve unknown values verbatim, warn once.
            if type_raw not in seen_unknown:
                logger.warning(
                    "wiki_compile_graph.edge_type.unknown",
                    value=type_raw,
                    note="preserved verbatim; expected canonical EdgeType",
                )
                seen_unknown.add(type_raw)
            type_value = type_raw
        yield EdgeRecord(
            src=record["src"],
            dst=record["dst"],
            type=type_value,
            weight=float(record.get("weight", 1.0)),
            evidence=record.get("evidence"),
            subtype=record.get("subtype"),
            note=record.get("note"),
        )


def _parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Split a Markdown body into ``(frontmatter_dict, body_text)``."""
    match = _FRONTMATTER_RE.match(text)
    if match is None:
        return {}, text
    raw = match.group(1)
    try:
        loaded = yaml.safe_load(raw)
    except yaml.YAMLError:
        # Malformed frontmatter — treat as missing rather than crash the
        # whole compile pass. The wiki-lint runner (9.158) catches this.
        return {}, text[match.end() :]
    if not isinstance(loaded, dict):
        return {}, text[match.end() :]
    return loaded, text[match.end() :]


def _entity_id_from_path(file_path: Path, wiki_root: Path) -> str:
    """``papers/arxiv-2401-00001.md`` → ``papers/arxiv-2401-00001``."""
    rel = file_path.relative_to(wiki_root)
    return rel.with_suffix("").as_posix()


def _aliases_for_entity(
    entity_id: str,
    frontmatter: dict[str, Any],
) -> frozenset[str]:
    """Return every string that resolves to ``entity_id`` via wikilink.

    Aliases include:

    * The bare slug (path tail).
    * The full ``<subdir>/<slug>`` form.
    * ``frontmatter["canonical_id"]`` if present.
    * Any string in ``frontmatter["aliases"]``.
    * Filename-style transforms of ``canonical_id`` (e.g.
      ``arxiv:2401.00001`` ⇆ ``arxiv-2401-00001``).
    """
    slug = entity_id.split("/", 1)[1]
    aliases: set[str] = {slug, entity_id}
    canonical = frontmatter.get("canonical_id")
    if isinstance(canonical, str) and canonical.strip():
        aliases.add(canonical.strip())
        # Filename-safe transform: replace ``:`` and ``.`` with ``-``.
        aliases.add(canonical.strip().replace(":", "-").replace(".", "-"))
    fm_aliases = frontmatter.get("aliases")
    if isinstance(fm_aliases, list):
        for a in fm_aliases:
            if isinstance(a, str) and a.strip():
                aliases.add(a.strip())
    return frozenset(aliases)


# Typed-list frontmatter fields scanned for wikilinks (Task 9.183).
# Order is fixed (``related_concepts`` first) so when multiple fields
# point at the same target, the dedup pass attributes the surviving
# edge to the earliest field — making lint output deterministic.
FRONTMATTER_LINK_FIELDS: tuple[str, ...] = ("related_concepts", "topics", "people")

# v0.4.9.1: map each typed-list frontmatter field to the implied
# typed-subdir prefix. Dangling edges sourced from these fields apply
# the prefix to their ``dst`` so the dangling row is shape-compatible
# with the corresponding resolved ``<type>/<slug>`` entity_id. Without
# this, ``wiki_graph_query``'s ``edge.dst.startswith("concepts/")``
# filter silently excludes real dangling rows even under
# ``include_dangling=True``, making the v0.4.9 ``--include-dangling``
# flag a no-op in production. The ``related_concepts`` field implies
# ``concepts/``; ``topics`` implies ``topics/``; ``people`` implies
# ``people/``. Targets that already carry a slash (e.g. user wrote
# ``[[concepts/X]]`` explicitly) are kept verbatim.
FRONTMATTER_FIELD_PREFIX: dict[str, str] = {
    "related_concepts": "concepts/",
    "topics": "topics/",
    "people": "people/",
}


def _extract_frontmatter_wikilinks(
    frontmatter: dict[str, Any],
    fields: tuple[str, ...] = FRONTMATTER_LINK_FIELDS,
) -> dict[str, tuple[str, ...]]:
    """Extract bare wikilink targets from typed-list frontmatter (Task 9.183).

    Recognises both ``[[X]]`` (plain) and ``'[[X]]'`` (yaml-quoted, what
    the digest writer emits) inside a YAML list. Bare strings (no
    wikilink syntax) are also tolerated — pre-v0.4 recipes occasionally
    used ``topics: [vlm]`` without the brackets — and treated as
    aliases for resolution-time lookup.
    """
    result: dict[str, tuple[str, ...]] = {}
    for fname in fields:
        raw = frontmatter.get(fname)
        if not isinstance(raw, list):
            continue
        targets: list[str] = []
        for item in raw:
            if not isinstance(item, str):
                continue
            stripped = item.strip()
            # Match wikilink syntax inside the value (handles both quoted
            # and bare forms uniformly).
            match = _WIKILINK_RE.match(stripped)
            if match is not None:
                targets.append(match.group(1).strip())
            elif stripped:
                # Bare string — treated as a target name / alias.
                targets.append(stripped)
        if targets:
            result[fname] = tuple(targets)
    return result


def _parse_entity_file(file_path: Path, wiki_root: Path) -> ParsedEntity | None:
    """Parse one ``.md`` file. Returns ``None`` for non-typed files.

    Files under :data:`LEGACY_SUBDIR_MAP` keys (e.g. ``sources/``) are
    reported with their canonical typed-subdir name (e.g. ``papers``)
    and the ``entity_id`` likewise normalised so downstream consumers
    treat them identically to canonical-layout files.
    """
    rel = file_path.relative_to(wiki_root)
    if not rel.parts:
        return None
    raw_subdir = rel.parts[0]
    # Map legacy → canonical entity type (Task 9.182).
    entity_type = LEGACY_SUBDIR_MAP.get(raw_subdir, raw_subdir)
    if entity_type not in TYPED_SUBDIRS:
        return None
    text = file_path.read_text(encoding="utf-8")
    frontmatter, body = _parse_frontmatter(text)
    raw_entity_id = _entity_id_from_path(file_path, wiki_root)
    # Normalise the entity_id when the file lives under a legacy
    # subdir — emit ``papers/<id>`` not ``sources/<id>`` so query
    # output is stable regardless of physical layout.
    if raw_subdir in LEGACY_SUBDIR_MAP:
        # raw_entity_id is ``<raw_subdir>/<basename>``; rewrite the prefix.
        _, _, basename = raw_entity_id.partition("/")
        entity_id = f"{entity_type}/{basename}"
    else:
        entity_id = raw_entity_id
    aliases = _aliases_for_entity(entity_id, frontmatter)
    body_wikilinks = tuple(_WIKILINK_RE.findall(body))
    frontmatter_links = _extract_frontmatter_wikilinks(frontmatter)
    return ParsedEntity(
        entity_id=entity_id,
        entity_type=entity_type,
        aliases=aliases,
        body_wikilinks=body_wikilinks,
        frontmatter=frontmatter,
        frontmatter_links=frontmatter_links,
    )


def _walk_typed_subdirs(
    wiki_root: Path,
    *,
    legacy_subdirs: tuple[str, ...] = (),
) -> Iterator[Path]:
    """Yield non-dotfile ``.md`` paths under each typed subdir.

    Walks the canonical :data:`TYPED_SUBDIRS` plus any explicitly
    enabled ``legacy_subdirs`` (typically ``("sources",)`` per Task
    9.182, when a v0.3.x vault hasn't been migrated yet). Files in
    legacy subdirs are surfaced as canonical-typed entities by
    :func:`_parse_entity_file` via :data:`LEGACY_SUBDIR_MAP`.
    """
    for subdir in (*TYPED_SUBDIRS, *legacy_subdirs):
        sub = wiki_root / subdir
        if not sub.is_dir():
            continue
        for md in sorted(sub.glob("*.md")):
            if md.name.startswith("."):
                continue
            yield md


def walk_entities(
    wiki_root: Path,
    *,
    legacy_subdirs: tuple[str, ...] = (),
) -> list[ParsedEntity]:
    """Public typed-subdir walker (used by wiki-lint task 9.158).

    Returns parsed entities from all four typed subdirs in entity-id
    sorted order. Skips dotfiles and non-typed subdirs (e.g. ``.graph``).

    Pass ``legacy_subdirs=("sources",)`` to also include v0.3.x-layout
    source papers (Task 9.182 / D-T transition window). Default off so
    pre-existing callers (notably ``wiki-lint``) keep their current
    behaviour until they explicitly opt in.
    """
    return sorted(
        (
            entity
            for path in _walk_typed_subdirs(wiki_root, legacy_subdirs=legacy_subdirs)
            if (entity := _parse_entity_file(path, wiki_root)) is not None
        ),
        key=lambda e: e.entity_id,
    )


def _resolve_legacy_subdirs(wiki_root: Path) -> tuple[str, ...]:
    """Return the legacy subdirs to walk, given the current state of ``wiki_root``.

    Task 9.182: when ``papers/`` is missing or empty AND a legacy subdir
    has at least one ``.md`` file, walk the legacy subdir and emit a
    one-shot ``graph.sources.legacy`` warning. Returns an empty tuple
    when the canonical layout is in use (no warning, no legacy walk).
    """
    papers_dir = wiki_root / "papers"
    canonical_count = sum(1 for _ in papers_dir.glob("*.md")) if papers_dir.is_dir() else 0
    if canonical_count > 0:
        return ()
    legacy: list[str] = []
    legacy_count_total = 0
    for subdir in LEGACY_SUBDIR_MAP:
        sub_dir = wiki_root / subdir
        if not sub_dir.is_dir():
            continue
        legacy_count = sum(1 for _ in sub_dir.glob("*.md"))
        if legacy_count > 0:
            legacy.append(subdir)
            legacy_count_total += legacy_count
    if legacy:
        logger.warning(
            "graph.sources.legacy wiki_root={wiki_root} subdirs={subdirs} "
            "files={files} action=run_paperwiki_wiki_compile_to_migrate",
            wiki_root=str(wiki_root),
            subdirs=tuple(legacy),
            files=legacy_count_total,
        )
    return tuple(legacy)


def _build_alias_map(
    entities: list[ParsedEntity],
) -> dict[str, str]:
    """Flatten entity aliases into ``alias -> entity_id``.

    Last-writer wins for collision; the runner is deterministic because
    entities are processed in sorted order.
    """
    alias_map: dict[str, str] = {}
    for entity in entities:
        for alias in entity.aliases:
            alias_map.setdefault(alias, entity.entity_id)
    return alias_map


def _infer_edge_type(src_kind: str, dst_kind: str) -> EdgeType:
    """v0.4.0 default-edge-type heuristic.

    * paper → paper: CITES
    * everything else: BUILDS_ON

    Users can hand-edit ``edges.jsonl`` for richer types post-compile.
    Future versions may parse section headings to auto-tag richer
    relations.
    """
    if src_kind == "papers" and dst_kind == "papers":
        return EdgeType.CITES
    return EdgeType.BUILDS_ON


def _build_records(
    entities: list[ParsedEntity],
    alias_map: dict[str, str],
) -> tuple[list[EdgeRecord], list[CitationRecord]]:
    """Resolve wikilinks (body + frontmatter) into edges + citations.

    Body wikilinks take precedence over frontmatter when both point at
    the same ``(target, edge_type)``: body edges have ``note=None`` and
    suppress the frontmatter one entirely (Task 9.183 dedup criterion).
    Frontmatter edges that survive get ``note="frontmatter:<field>"``
    so wiki-lint can flag stale frontmatter still pointing at deleted
    body targets.
    """
    edges: list[EdgeRecord] = []
    citations: list[CitationRecord] = []
    entity_kind_by_id = {e.entity_id: e.entity_type for e in entities}
    for entity in entities:
        cited_papers: list[str] = []
        # ``(dst, edge_type_value)`` pairs already emitted from this
        # entity's body — frontmatter edges that match get suppressed.
        seen: set[tuple[str, str]] = set()
        for raw_target in entity.body_wikilinks:
            target = raw_target.strip()
            if not target:
                continue
            resolved = alias_map.get(target)
            if resolved == entity.entity_id:
                # Self-link — never a meaningful edge.
                continue
            if resolved is None:
                # Task 9.226: emit dangling edge so the graph reflects
                # user intent. Pre-v0.4.9 these were silently dropped;
                # v0.4.9 keeps them with ``note="dangling:body"`` so
                # consumers can distinguish dangling from resolved and
                # filter on demand. The default edge type is BUILDS_ON
                # since we cannot infer dst kind without a resolved
                # entity. ``dst`` is the raw (unresolved) target string
                # the user authored. ``wiki_graph_query`` excludes
                # ``dangling:*`` rows by default — opt in via
                # ``include_dangling=True`` or ``--include-dangling``.
                edge_type = EdgeType.BUILDS_ON
                edge_type_str = edge_type.value
                seen.add((target, edge_type_str))
                edges.append(
                    EdgeRecord(
                        src=entity.entity_id,
                        dst=target,
                        type=edge_type,
                        note="dangling:body",
                    )
                )
                continue
            dst_kind = entity_kind_by_id.get(resolved, "")
            edge_type = _infer_edge_type(entity.entity_type, dst_kind)
            edge_type_str = edge_type.value if isinstance(edge_type, EdgeType) else edge_type
            seen.add((resolved, edge_type_str))
            edges.append(
                EdgeRecord(
                    src=entity.entity_id,
                    dst=resolved,
                    type=edge_type,
                )
            )
            if entity.entity_type == "papers" and dst_kind == "papers":
                cited_papers.append(resolved)
        # Task 9.183 — harvest typed-list frontmatter into edges.
        # Iterate fields in fixed order so duplicate-target attribution
        # is deterministic across compiles.
        for field_name in FRONTMATTER_LINK_FIELDS:
            for raw_target in entity.frontmatter_links.get(field_name, ()):
                target = raw_target.strip()
                if not target:
                    continue
                resolved = alias_map.get(target)
                if resolved == entity.entity_id:
                    continue
                if resolved is None:
                    # Task 9.226: emit dangling edge originating from a
                    # typed-list frontmatter field. ``note`` records the
                    # field name so consumers (and future wiki-lint
                    # plumbing in 9.228) can distinguish body wikilinks
                    # from ``related_concepts`` / ``topics`` / ``people``
                    # declarations.
                    #
                    # v0.4.9.1: apply the field-implied typed-subdir
                    # prefix to ``dst`` so the dangling row matches the
                    # ``<type>/<slug>`` shape that resolved edges use.
                    # This lets ``wiki_graph_query``'s existing
                    # ``edge.dst.startswith("concepts/")`` (etc.) filter
                    # surface dangling rows when ``include_dangling``
                    # is set, instead of silently excluding them. If
                    # the user already typed an explicit prefix in
                    # their wikilink (e.g. ``[[concepts/X]]``), the
                    # target is kept as-is to avoid double-prefixing.
                    prefix = FRONTMATTER_FIELD_PREFIX.get(field_name, "")
                    dangling_dst = target if "/" in target else f"{prefix}{target}"
                    edge_type = EdgeType.BUILDS_ON
                    edge_type_str = edge_type.value
                    key = (dangling_dst, edge_type_str)
                    if key in seen:
                        # Body already emitted a dangling row for the
                        # same target — body wins (closer to prose);
                        # frontmatter origin is suppressed to dedupe.
                        continue
                    seen.add(key)
                    edges.append(
                        EdgeRecord(
                            src=entity.entity_id,
                            dst=dangling_dst,
                            type=edge_type,
                            note=f"dangling:frontmatter:{field_name}",
                        )
                    )
                    continue
                dst_kind = entity_kind_by_id.get(resolved, "")
                edge_type = _infer_edge_type(entity.entity_type, dst_kind)
                edge_type_str = edge_type.value if isinstance(edge_type, EdgeType) else edge_type
                key = (resolved, edge_type_str)
                if key in seen:
                    # Body already covers this edge — body wins (closer
                    # to the user's prose); frontmatter origin is
                    # suppressed to dedupe.
                    continue
                seen.add(key)
                edges.append(
                    EdgeRecord(
                        src=entity.entity_id,
                        dst=resolved,
                        type=edge_type,
                        note=f"frontmatter:{field_name}",
                    )
                )
                if entity.entity_type == "papers" and dst_kind == "papers":
                    cited_papers.append(resolved)
        if entity.entity_type == "papers" and cited_papers:
            citations.append(
                CitationRecord(
                    paper=entity.entity_id,
                    references=tuple(sorted(set(cited_papers))),
                )
            )
    return edges, citations


def _sort_edges(edges: list[EdgeRecord]) -> list[EdgeRecord]:
    """Deterministic sort key: ``(src, dst, type, subtype, evidence, note)``.

    ``note`` (Task 9.183) is included so frontmatter-origin edges sort
    stably after body edges for the same ``(src, dst, type)`` triple
    when both end up in the list (e.g. multi-field frontmatter where
    body has unrelated edges).
    """

    def _key(e: EdgeRecord) -> tuple[str, str, str, str, str, str]:
        type_str = e.type.value if isinstance(e.type, EdgeType) else e.type
        return (e.src, e.dst, type_str, e.subtype or "", e.evidence or "", e.note or "")

    return sorted(edges, key=_key)


def _sort_citations(records: list[CitationRecord]) -> list[CitationRecord]:
    return sorted(records, key=lambda r: r.paper)


async def _write_jsonl_atomic(path: Path, records: list[dict[str, Any]]) -> None:
    """Write JSONL with deterministic key ordering, atomic same-fs."""
    body = "".join(
        json.dumps(record, sort_keys=True, ensure_ascii=False) + "\n" for record in records
    )
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    async with aiofiles.open(tmp_path, "w", encoding="utf-8") as fh:
        await fh.write(body)
    tmp_path.replace(path)


async def compile_graph(
    vault_path: Path,
    *,
    wiki_subdir: str = WIKI_SUBDIR,
    force_rebuild: bool = False,
) -> CompileGraphResult:
    """Walk the wiki, build edges + citations, write the sidecar JSONL.

    Args:
        vault_path: Path to the user's Obsidian vault root.
        wiki_subdir: Subdir under ``vault_path`` holding the wiki notes.
            Defaults to :data:`paperwiki.config.layout.WIKI_SUBDIR`.
        force_rebuild: When True, rebuild even if ``graph_is_stale``
            reports the cache is fresh. Used by ``--rebuild`` CLI flag.

    Returns:
        :class:`CompileGraphResult` with counts + sidecar paths.

    Raises:
        :class:`PaperWikiError`: if ``vault_path`` is missing or the
            ``Wiki/`` subdir does not exist.
    """
    wiki_root = vault_path / wiki_subdir
    if not wiki_root.is_dir():
        msg = f"wiki root missing: {wiki_root}"
        raise PaperWikiError(msg)
    graph_dir = wiki_root / GRAPH_SUBDIR
    edges_path = graph_dir / EDGES_FILENAME
    citations_path = graph_dir / CITATIONS_FILENAME

    # Task 9.182 — emit-once legacy warning + legacy walk when papers/
    # is empty. Both code paths below (cache-fresh + full rebuild) use
    # the same resolved tuple so the entity count stays consistent.
    legacy_subdirs = _resolve_legacy_subdirs(wiki_root)

    if not force_rebuild and not graph_is_stale(vault_path, wiki_subdir=wiki_subdir):
        # Cache is fresh — return summary without touching disk.
        logger.info(
            "wiki_compile_graph.skip_fresh_cache",
            edges_path=str(edges_path),
        )
        return CompileGraphResult(
            entity_count=sum(
                1 for _ in _walk_typed_subdirs(wiki_root, legacy_subdirs=legacy_subdirs)
            ),
            edge_count=sum(1 for line in edges_path.read_text().splitlines() if line.strip()),
            citation_count=sum(
                1 for line in citations_path.read_text().splitlines() if line.strip()
            )
            if citations_path.exists()
            else 0,
            edges_path=edges_path,
            citations_path=citations_path,
        )

    graph_dir.mkdir(parents=True, exist_ok=True)

    logger.info("wiki_compile_graph.walk.start", wiki_root=str(wiki_root))
    entities = sorted(
        (
            entity
            for path in _walk_typed_subdirs(wiki_root, legacy_subdirs=legacy_subdirs)
            if (entity := _parse_entity_file(path, wiki_root)) is not None
        ),
        key=lambda e: e.entity_id,
    )
    logger.info(
        "wiki_compile_graph.walk.complete",
        entity_count=len(entities),
    )

    alias_map = _build_alias_map(entities)
    edges, citations = _build_records(entities, alias_map)
    edges = _sort_edges(edges)
    citations = _sort_citations(citations)

    logger.info(
        "wiki_compile_graph.write.start",
        edge_count=len(edges),
        citation_count=len(citations),
    )
    await _write_jsonl_atomic(edges_path, [e.to_jsonable() for e in edges])
    await _write_jsonl_atomic(citations_path, [c.to_jsonable() for c in citations])
    logger.info(
        "wiki_compile_graph.write.complete",
        edges_path=str(edges_path),
        citations_path=str(citations_path),
    )

    return CompileGraphResult(
        entity_count=len(entities),
        edge_count=len(edges),
        citation_count=len(citations),
        edges_path=edges_path,
        citations_path=citations_path,
    )


@app.command()
def main(
    vault: Annotated[
        Path,
        typer.Argument(
            help="Path to the Obsidian vault root.",
            exists=True,
            file_okay=False,
            dir_okay=True,
        ),
    ],
    wiki_subdir: Annotated[
        str,
        typer.Option("--wiki-subdir", help="Wiki subdir under the vault."),
    ] = WIKI_SUBDIR,
    rebuild: Annotated[
        bool,
        typer.Option(
            "--rebuild",
            help="Force rebuild even when the cache is fresh.",
        ),
    ] = False,
) -> None:
    """Materialise ``<vault>/Wiki/.graph/{edges,citations}.jsonl``."""
    configure_runner_logging()
    result = asyncio.run(compile_graph(vault, wiki_subdir=wiki_subdir, force_rebuild=rebuild))
    typer.echo(
        json.dumps(
            {
                "entity_count": result.entity_count,
                "edge_count": result.edge_count,
                "citation_count": result.citation_count,
                "edges_path": str(result.edges_path),
                "citations_path": str(result.citations_path),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    app()


__all__ = [
    "CITATIONS_FILENAME",
    "EDGES_FILENAME",
    "GRAPH_SUBDIR",
    "TYPED_SUBDIRS",
    "CitationRecord",
    "CompileGraphResult",
    "EdgeRecord",
    "ParsedEntity",
    "compile_graph",
    "graph_is_stale",
    "iter_edges_jsonl",
    "walk_entities",
]
