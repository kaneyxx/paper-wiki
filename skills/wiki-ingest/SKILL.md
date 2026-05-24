---
name: wiki-ingest
description: Ingests a new source paper into the wiki by regenerating affected concept articles. Use when /paper-wiki:wiki-ingest is invoked, when a fresh source lands in Wiki/papers/ via analyze or digest, or when the user says "fold this paper into the wiki" or "update the wiki with X".
---

# paper-wiki Wiki Ingest

## Overview

Ingest folds a single source into the wiki. The runner enumerates which
concept articles already reference the source — those need
re-synthesis — and which concepts the source's own
`related_concepts` frontmatter hints at but don't yet exist in the
wiki. Claude then synthesizes the new prose for each affected concept
and writes it back via the markdown wiki backend.

This is the heart of the Karpathy / kytmanov LLM-Wiki loop. Run it
whenever a new source lands so concepts stay current and contradictions
do not pile up.

## When to Use

- The user types `/paper-wiki:wiki-ingest <canonical-id>`.
- The `analyze` SKILL has just written a new file under `Sources/` and
  passes control here.
- The `digest` reporter ran with `wiki_backend: true` and dropped new
  source files into `Wiki/papers/` — ingest each one in turn.
- The user says "fold this paper into my wiki" / "update the concepts
  for this source".

**Do not use** when the user is asking a research question (route to
`wiki-query`) or to refresh the index (route to `wiki-compile`).

## Process

1. **Resolve the source id.** Accept `arxiv:1234.5678`, `s2:<paperId>`,
   or a fuzzy title; normalize to a canonical id via the
   `paperwiki._internal.normalize` helpers if the user gave a URL.
2. **Run the planner.** Run this exact bash to invoke the wiki-ingest
   runner via the shim. The CLI subcommand name is `wiki-ingest` (with
   hyphen) — same as the slash command — even though the underlying
   Python module is `paperwiki.runners.wiki_ingest_plan`. The
   `export PATH=...` line is mandatory — fresh-install users may not
   have `~/.local/bin` on PATH yet (D-9.34.6).

   ```bash
   source "$HOME/.local/lib/paperwiki/bash-helpers.sh" 2>/dev/null || {
       echo "ERROR: paper-wiki bash-helpers missing at ~/.local/lib/paperwiki/bash-helpers.sh." >&2
       echo "  Fix: exit Claude Code and re-open — the SessionStart hook installs the helper." >&2
       echo "  Persistent failures: ~/.local/lib/ may be unwritable; re-run \$CLAUDE_PLUGIN_ROOT/hooks/ensure-env.sh." >&2
       exit 1
   }
   paperwiki_ensure_path
   paperwiki wiki-ingest <vault> <canonical-id>
   ```

   **If the user (or upstream digest auto-chain) passed the
   `--auto-bootstrap` flag, append it to this CLI invocation:**

   ```bash
   paperwiki wiki-ingest <vault> <canonical-id> --auto-bootstrap
   ```

   The flag tells the runner to auto-stub any concepts in
   `suggested_new_concepts` that don't yet exist, BEFORE the
   affected-concepts loop runs — so a fresh vault doesn't dead-end on
   paper #1. Read the JSON; with the flag set, it includes a
   `created_stubs` field listing the freshly-created concept names.
   Citation folding is implicit when `--auto-bootstrap` is set; there
   is no separate citation-folding flag (the runner has never accepted
   one).
3. **Honor `source_exists`.** If `source_exists` is `false`, stop and
   ask the user to run `/paper-wiki:analyze <id>` first; ingest cannot
   work without a source file under `Wiki/papers/`.
4. **Read the runner's summary.** The runner's JSON output now contains
   `folded_citations: [...]` listing concepts whose `sources:` list was
   atomically updated by the runner with the new source's canonical_id.
   Do NOT Read or Edit those concept files yourself — the runner did it.
   Surface a one-line summary to the user:
   `"folded source into N pre-existing concepts: <names>"`.

4b. **(Manual mode only — no `--auto-bootstrap`.)** For each name in
   `affected_concepts`: read the existing concept body, fetch the new
   source's content, and synthesize an updated body that incorporates
   the new evidence without dropping prior synthesis. Respect
   `status: reviewed` — merge into a draft section rather than
   overwriting reviewed prose. Persist via
   `MarkdownWikiBackend.upsert_concept(name=..., body=..., sources=[...],
   confidence=..., status="draft")`.

5. **Optionally bootstrap suggested concepts.** **If you invoked the
   runner with `--auto-bootstrap` in Step 2 (the digest auto-chain path),
   SKIP this step entirely** — the runner already wrote stubs for each
   name in `suggested_new_concepts`, and the runner already folded the
   source citation into each pre-existing concept via `folded_citations`.
   Just include the `created_stubs` and `folded_citations` counts in your
   summary. Do NOT write any inline Python (`<<PYEOF`, `python -c`, etc.)
   to manually call `MarkdownWikiBackend.upsert_concept` — that is the
   v0.3.7 black-magic workaround the v0.3.9 runner specifically replaces.

   Otherwise (manual `/paper-wiki:wiki-ingest <id>` invocation, no flag),
   walk `suggested_concepts` and, for each, ask the user whether to
   create the concept (yes/no/skip-all). If yes, generate a first draft
   body and call `upsert_concept` with `status="draft"`.
6. **Append to the wiki log.** Run `paperwiki wiki-log "wiki-ingest
   <canonical-id> -> <n> concepts updated"` (same shim / PATH as Step 2).
   The runner timestamps the line and writes it to the hidden
   `<vault>/.paperwiki/wiki-log.md`, which Obsidian ignores (leading-dot
   directory) so it never clutters the note tree.

## Auto-bootstrap mode

When invoked with the `--auto-bootstrap` flag (by the digest auto-chain
**only** — never for manual `/paper-wiki:wiki-ingest <id>` calls), the
ingest SKILL changes its behavior for missing concepts:

**Stub frontmatter shape:**
```yaml
---
name: <concept-name>
tags: [auto-created]
created: <YYYY-MM-DD>
auto_created: true
---
```

**Sentinel body template (two paragraphs):**
```
_Auto-created during digest auto-ingest. This stub is intentionally empty until you run /paper-wiki:wiki-ingest on the source paper to synthesize a proper concept article._

_Lint with /paper-wiki:wiki-lint to surface all stubs that still need review._
```

**Two-step flow:**

1. **Stub all missing concepts.** Walk `suggested_new_concepts`; for each
   that has no existing concept article, write a stub with the frontmatter
   and sentinel body above. No user confirmation prompt — this is the
   auto-chain path.
2. **Run the normal update loop.** The update loop now finds the newly
   stubbed concepts and folds in the source citation as usual.
3. **Emit a summary line:** `"created N stubs, updated M concepts"` so
   the digest SKILL can surface progress to the user.

**When NOT to use this flag:** Manual `/paper-wiki:wiki-ingest <id>`
invocations must NOT pass `--auto-bootstrap`. Interactive runs are where
the user wants quality control over new concepts — the existing
user-confirmation safeguard (Step 5 in the Process above) must remain
for interactive use. The flag is for the digest auto-chain only.

## Common Rationalizations

| Excuse | Why it's wrong |
|---|---|
| "The user just gave me an arxiv URL; I can synthesize from memory." | Wrong abstracts and made-up methods sneak in. Always read the actual source file written by analyze. |
| "Overwriting a `reviewed` concept is fine; I'm just refreshing." | Reviewed status is the user's signal that the prose is correct. Merge or branch into a draft section; never silently overwrite. |
| "If `source_exists` is false I'll just synthesize from the URL." | The dedup filter relies on the source file's frontmatter. No file means future digests recommend the same paper again. Run analyze first. |
| "I'll skip the wiki-log; the user doesn't read it." | It is the wiki's audit trail — the record of what was folded in and when. One `paperwiki wiki-log` call is cheap; skipping it silently erodes that history. |
| "I'll auto-bootstrap during interactive use too — saves the user a click." | Interactive runs are where the user wants quality control over new concepts. The flag is digest-auto-chain only; do not pass it for manual invocations. |
| "I'll skip the sentinel body — frontmatter is enough." | Body sentinel makes wiki-lint detection robust to frontmatter format drift. Both the `auto_created: true` field and the sentinel body are required. |

## Red Flags

- The runner returns no `affected_concepts` and no `suggested_concepts`:
  the source has zero topical hooks. Either the analyze step lost the
  metadata (re-run analyze) or the wiki has no relevant concepts yet
  (offer to seed one).
- The same source id keeps re-ingesting on every run: the digest
  reporter is double-firing. Tell the user, do not hide the duplicate.
- A "suggested concept" name collides with an existing concept after
  case folding: surface to the user and let them rename.
- The synthesis would exceed ~600 lines: the wiki-lint runner will
  flag it. Trim or split before committing.

## Verification

- `paperwiki wiki-ingest` exits 0.
- Each affected concept's `last_synthesized` field is today's date.
- Each affected concept's `sources` list contains the ingested
  canonical id at most once.
- `<vault>/.paperwiki/wiki-log.md` gains exactly one new line.
- `/paper-wiki:wiki-lint` shows no `BROKEN_LINK` findings introduced
  by the new prose.
