# paper-wiki

> A personal research-wiki builder for Claude Code. Pipeline-driven
> paper ingestion, a persistent knowledge-accumulating wiki, and zero
> LLM API keys — Claude Code itself is the LLM.

`paper-wiki` turns the firehose of academic publishing into a curated,
queryable, compounding wiki — all from inside Claude Code. It fetches
papers from arXiv, Semantic Scholar, and (optionally) paperclip's
biomedical corpus; scores them against your interests; saves durable
notes; and lets Claude synthesize concept articles that link sources
together.

It follows a simple three-step model:

```
① Collect              ② Build knowledge        ③ Use
digest / analyze   →   wiki-ingest          →   wiki-query / wiki-graph
(papers land in        (synthesize concept      (ask your wiki,
 Wiki/papers/)          articles + graph)        cited answers + graph)
```

## Prerequisites

- **Python ≥ 3.11** — the plugin self-installs its virtualenv on first
  session via `hooks/ensure-env.sh` (uses `uv` when available, else
  `python3 -m venv`).
- **Claude Code CLI ≥ 2.1.119** — paper-wiki *is* a Claude Code plugin;
  its SKILLs run inside Claude Code, not standalone.
- **Optional — [Semantic Scholar API key](https://www.semanticscholar.org/product/api#api-key-form)**
  (free): raises the rate limit from ~1 to 100 req/s. Recommended.
- **Optional — [paperclip](https://gxl.ai/blog/paperclip)** for
  biomedical literature (bioRxiv / medRxiv / PMC). See
  [Biomedical literature](#optional-biomedical-literature).

## Install

In Claude Code:

```text
/plugin marketplace add kaneyxx/paper-wiki
/plugin install paper-wiki@paper-wiki
```

The Python environment self-installs on first session — no manual setup.

## Quick start

```text
1. /paper-wiki:setup                    # one-time wizard: vault, topics, API key
2. /paper-wiki:digest                   # pull & score recent papers on your topics
3. /paper-wiki:wiki-ingest arxiv:2401.12345   # fold a paper into concept articles
4. /paper-wiki:wiki-query "what I know about X"   # ask your wiki, get cited answers
```

The wizard writes `~/.config/paper-wiki/recipes/daily.yaml` (your
personal recipe) and `~/.config/paper-wiki/secrets.env` (API keys,
`chmod 600`). Re-running it is non-destructive (Keep / Reconfigure /
Edit one piece).

---

## Usage

paper-wiki is a daily loop: **collect → build knowledge → use**, with
periodic maintenance.

```
every day:   /paper-wiki:digest                  # see what's new
             /paper-wiki:wiki-ingest <id>         # fold 1–3 papers into the wiki
anytime:     /paper-wiki:wiki-query <question>    # use the accumulated knowledge
weekly:      /paper-wiki:wiki-lint                # health-check
```

> **Why two steps to "use"?** `digest` only *collects* papers into
> `Wiki/papers/`. `wiki-ingest` *synthesizes* them into concept
> articles. `wiki-query` / `wiki-graph` read those concepts — so ingest
> first, then query.

### ① Collect papers

**`/paper-wiki:digest`** — your main tool. Runs your recipe (topics +
keywords) against arXiv + Semantic Scholar, scores and ranks results,
writes a dated digest, and drops per-paper notes into `Wiki/papers/`.

```text
/paper-wiki:digest                 # today, default recipe
/paper-wiki:digest weekly          # a named recipe (recipes/weekly.yaml)
/paper-wiki:digest 2026-05-20      # a specific date
```

If your recipe sets `auto_ingest_top: 3`, the top 3 papers are
auto-folded into concept stubs at the end of the run — run
`wiki-ingest` on them later to synthesize full articles.

**`/paper-wiki:analyze`** — deep-analyze one paper into a structured
note. Accepts an arXiv id, URL, `s2:<id>`, or a fuzzy title.

```text
/paper-wiki:analyze arxiv:2605.05810
/paper-wiki:analyze https://arxiv.org/abs/2605.05810
```

**`/paper-wiki:bio-search`** — search bioRxiv / medRxiv / PMC (requires
the paperclip MCP server).

```text
/paper-wiki:bio-search glaucoma vision-language model
```

### ② Build knowledge

**`/paper-wiki:wiki-ingest`** — the heart of the loop. Reads a source
paper and updates (or creates) the concept articles it touches. Folds
the new evidence into existing prose without clobbering anything you've
marked `status: reviewed`.

```text
/paper-wiki:wiki-ingest arxiv:2605.06295
```

**`/paper-wiki:extract-images`** — pull real figures from an arXiv
source tarball into a paper note (arXiv only).

```text
/paper-wiki:extract-images arxiv:2605.07367
```

### ③ Use your wiki

**`/paper-wiki:wiki-query`** — ask a natural-language question. Keyword
search across concepts *and* sources; Claude synthesizes an answer
grounded **only** in your wiki, each claim cited with a `[[wikilink]]`.

```text
/paper-wiki:wiki-query what are the failure modes of VLMs on medical images
/paper-wiki:wiki-query which papers use knowledge graphs for reasoning
```

**`/paper-wiki:wiki-graph`** — structured queries over the typed-entity
knowledge graph (not free text). Three query types:

```text
/paper-wiki:wiki-graph papers citing vision-multimodal
/paper-wiki:wiki-graph concepts in topic vision-multimodal
/paper-wiki:wiki-graph collaborators of <author>
```

The graph cache auto-rebuilds when notes change — the first query after
edits pays a one-time cost; later ones are instant.

### ④ Maintain

**`/paper-wiki:wiki-lint`** — health-check: orphan concepts, stale
entries, broken wikilinks, oversized articles. Proposes fixes; never
auto-applies.

**`/paper-wiki:wiki-compile`** — deterministic rebuild of
`Wiki/index.md` (your wiki's table of contents) and the graph cache.

### Command reference

Every operation works both inside Claude Code (slash command, with LLM
synthesis) and from a terminal (`paperwiki <cmd>`, deterministic and
cron-friendly).

| Slash command | CLI | What it does |
|---|---|---|
| `/paper-wiki:setup` | — | One-time wizard: vault, topics, API key, auto-ingest depth. |
| `/paper-wiki:digest` | `paperwiki digest <recipe>` | Fetch → filter → score → write a dated digest; auto-ingest top N. |
| `/paper-wiki:analyze` | — | Deep-analyze one paper into a structured note. |
| `/paper-wiki:bio-search` | — | Search bioRxiv / medRxiv / PMC via paperclip MCP. |
| `/paper-wiki:wiki-ingest` | `paperwiki wiki-ingest <vault> <id>` | Fold a source into concept articles. |
| `/paper-wiki:extract-images` | `paperwiki extract-images <vault> <id>` | Embed real arXiv figures into a paper note. |
| `/paper-wiki:wiki-query` | `paperwiki wiki-query <vault> <q>` | Search concepts + sources; cited answer. |
| `/paper-wiki:wiki-graph` | `paperwiki wiki-graph <vault> …` | Papers-citing / concepts-in-topic / collaborators-of. |
| `/paper-wiki:wiki-lint` | `paperwiki wiki-lint <vault>` | Health-check; proposes fixes. |
| `/paper-wiki:wiki-compile` | `paperwiki wiki-compile <vault>` | Rebuild `Wiki/index.md` + graph cache. |
| `/paper-wiki:migrate-recipe` | `paperwiki migrate-recipe <recipe>` | Update a recipe to the latest template keywords. |
| `/paper-wiki:migrate-sources` | `paperwiki migrate-sources <vault>` | Upgrade legacy paper notes to the current format. |
| `/paper-wiki:status` | `paperwiki status` | Install state (versions, enabled plugins). |
| `/paper-wiki:update` | `paperwiki update` | Refresh the plugin; see [Upgrading](#upgrading). |
| `/paper-wiki:uninstall` | `paperwiki uninstall` | Print / run the safe uninstall path. |

## How it works

paper-wiki composes a four-stage async pipeline, each stage a pluggable
`Protocol`:

```text
Source(s) → Filter(s) → Scorer → Reporter(s)
                              ↓
                       optional WikiBackend
```

A YAML **recipe** declares which plugins to use and how to configure
them, so a full research workflow is data, not code.

The wiki layer (`MarkdownWikiBackend` + the five `wiki-*` SKILLs)
implements the [Karpathy LLM-Wiki](https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f)
loop — Ingest / Query / Lint / Compile, plus a typed-entity Graph.
Concept articles cite sources via frontmatter; sources cite concepts via
wikilinks; lint surfaces contradictions and stale entries.

## Configuration

### Vault layout

paper-wiki creates this under your vault (default `~/Documents/Paper-Wiki`):

```text
<vault>/
├── Daily/            # one digest note per day
├── Wiki/
│   ├── index.md      # auto-generated table of contents
│   ├── papers/       # one note per ingested paper
│   ├── concepts/     # synthesized concept articles
│   └── topics/       # topic notes (knowledge-graph grouping)
└── .paperwiki/       # hidden state (logs, ledgers, graph cache) — Obsidian ignores it
```

Every subdirectory is overridable per-recipe (e.g. `daily_subdir:
10_Daily`). Internal state lives under the leading-dot `.paperwiki/`
and `.graph/` directories, which Obsidian skips — they never clutter
your note tree.

### Recipe & API key

The setup wizard writes your recipe and secrets file for you — and asks
whether to keep the recipe under `~/.config/paper-wiki/` (default) or
inside the vault at `<vault>/.paperwiki/recipes/` (portable with vault
sync, Obsidian-invisible; the API key always stays in `secrets.env`,
never in the vault). To edit by hand, recipes under `recipes/*.yaml` are
templates:

```bash
cp recipes/daily-arxiv.yaml ~/.config/paper-wiki/recipes/daily.yaml
# then edit topics/keywords and vault paths
```

Store the Semantic Scholar key out of any YAML — recipes reference it via
`api_key_env: PAPERWIKI_S2_API_KEY`:

```bash
mkdir -p ~/.config/paper-wiki
echo 'export PAPERWIKI_S2_API_KEY="<your-key>"' > ~/.config/paper-wiki/secrets.env
chmod 600 ~/.config/paper-wiki/secrets.env
```

### Bundled recipes

| Recipe | What it does |
|---|---|
| `recipes/daily-arxiv.yaml` | Daily arXiv pull (cs.AI/LG/CL/CV) + dedup + Obsidian digest. |
| `recipes/weekly-deep-dive.yaml` | Weekly cadence, broader window for deeper review. |
| `recipes/sources-only.yaml` | Source stage only — handy for development/debug. |
| `recipes/biomedical-weekly.yaml` | paperclip CLI + dedup + wiki backend for biomedical preprints. |

### Where things live on disk

```bash
paperwiki where            # human-readable tree with sizes
paperwiki where --json     # machine-parseable
```

The user-controlled root (recipes + secrets + shared venv) defaults to
`~/.config/paper-wiki` and is overridable with `PAPERWIKI_HOME`. The
plugin cache lives under `~/.claude/plugins/cache/paper-wiki/`.

## Upgrading

```bash
paperwiki update
```

This pulls the latest marketplace clone, detects version drift, backs up
the stale cache, and prunes the plugin JSON entries. Then follow the
printed steps:

```text
/exit          # leave the current session
claude         # start a fresh session
/plugin install paper-wiki@paper-wiki
```

> **A fresh session is required after any version bump.** Start a
> brand-new `claude` — **not** `claude -c` (which resumes the stale
> session), and `/reload-plugins` is **not** enough either. The
> SessionStart hook that bootstraps the new version's virtualenv only
> fires on a fresh process; skipping it leaves SKILLs shelling out to a
> not-yet-installed binary.

If the CLI isn't available yet (fresh machine), use the manual fallback:
`/plugin uninstall paper-wiki@paper-wiki` → `/plugin install
paper-wiki@paper-wiki` → fresh `claude` session.

## Uninstall

`paperwiki uninstall` is flag-driven; the default touches only the
plugin cache + JSON entries.

| Flag | Adds to removal |
|---|---|
| (none) | Plugin cache + `installed_plugins.json` / `settings.json` entries. |
| `--everything` | `~/.config/paper-wiki/` (recipes, secrets, venv), the `~/.local/bin/paperwiki` shim, the marketplace clone. |
| `--purge-vault PATH` | paperwiki-created files under PATH (`Daily/`, `Wiki/`, `.paperwiki/`, …); preserves `.obsidian/` and your own notes. |
| `--nuke-vault` | (with `--purge-vault`) `rm -rf PATH` instead of surgical removal. |
| `--yes` / `-y` | Skip confirmation. |

```bash
paperwiki where        # inventory first
paperwiki uninstall    # plugin layer only (asks to confirm)
```

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `0 recommendations` on a fresh vault | Weekend UTC — arXiv has no new submissions | Raise `lookback_days` to 3+ in the arxiv source. |
| `arxiv` HTTP 503 | arXiv per-IP throttle | Wait an hour; it recovers per-IP. |
| `s2.parse.skip`, 0 papers | Missing Semantic Scholar key | Set `PAPERWIKI_S2_API_KEY`. |
| S2 query with `OR` returns 0 | S2 has no boolean operators | Use one phrase, or stack multiple `semantic_scholar` sources. |
| Recency filter drops everything | `recency.max_days` < a source's `lookback_days` | Make `recency.max_days ≥ max(lookback_days)`. |
| `/plugin install` says "already installed" but SKILLs are missing | Stale plugin state | Uninstall + reinstall, then a **fresh** `claude` session. |
| `.venv/bin/paperwiki: No such file or directory` | Installed without a fresh session, so the venv hasn't bootstrapped | Re-run `paperwiki status` from a terminal (the shim self-bootstraps), or `/exit` and reopen `claude`. |

## Optional: biomedical literature

paper-wiki integrates with [paperclip](https://gxl.ai/blog/paperclip)
(8M+ papers across bioRxiv, medRxiv, PMC) through two independent paths:

- **paperclip CLI** — used by `PaperclipSource` and the
  `biomedical-weekly.yaml` recipe. Install per the paperclip docs.
- **paperclip MCP** — used by `/paper-wiki:bio-search`. Register once:

  ```bash
  claude mcp add --transport http --scope user paperclip https://paperclip.gxl.ai/mcp
  ```

  Then `/mcp` → `paperclip` → **Authenticate**.

paperclip is opt-in — every other SKILL works without it. See
[`docs/paperclip-setup.md`](docs/paperclip-setup.md).

## Architecture & contributing

- [SPEC.md](SPEC.md) — operating contract (domain models, protocols, error codes)
- [docs/wiki.md](docs/wiki.md) — wiki ingest/query/lint/compile/graph reference
- [docs/paperclip-setup.md](docs/paperclip-setup.md) — paperclip MCP setup
- [CHANGELOG.md](CHANGELOG.md) — release history

The Python implementation lives under `src/paperwiki/`. End users never
import it — SKILLs invoke it via `python -m paperwiki.runners.<name>`.

```bash
ruff check src tests && ruff format --check src tests
mypy --strict src
pytest -q
claude plugin validate .
```

## License

[GPL-3.0](LICENSE)
