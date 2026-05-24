"""Wiki-operation audit log.

The wiki SKILLs (``wiki-ingest``, ``wiki-compile``, ``wiki-lint``) append
one human-readable line per operation. This chronicle used to live at the
visible ``Wiki/_log.md`` note, which cluttered the Obsidian vault. It now
lives at ``<vault>/.paperwiki/wiki-log.md`` next to the dedup and
run-status ledgers — the leading-dot directory keeps it out of Obsidian's
note index, search results, tag pane, and graph view (Obsidian skips
dotfiles by convention).

No paper-wiki runner *reads* this log; it is a human-facing audit trail
only. Writes are single-shot (open in append mode + one ``write()``) so
concurrent SKILL invocations interleave at line boundaries rather than
corrupting each other's payloads — the same discipline as
:mod:`paperwiki._internal.run_status`.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

__all__ = [
    "WIKI_LOG_DIR",
    "WIKI_LOG_FILE",
    "append_wiki_log",
    "wiki_log_path",
]


WIKI_LOG_DIR = ".paperwiki"
"""Hidden vault subdir shared with the dedup and run-status ledgers.

The leading dot keeps the file invisible in Obsidian's note pane, graph,
search, and tag views.
"""

WIKI_LOG_FILE = "wiki-log.md"
"""One-line-per-operation markdown chronicle under :data:`WIKI_LOG_DIR`."""


def wiki_log_path(vault_path: Path) -> Path:
    """Return ``<vault>/.paperwiki/wiki-log.md`` (not guaranteed to exist)."""
    return vault_path / WIKI_LOG_DIR / WIKI_LOG_FILE


def append_wiki_log(vault_path: Path, message: str) -> Path:
    """Append one timestamped line to ``<vault>/.paperwiki/wiki-log.md``.

    The stored line is ``- <iso8601-utc> <message>``. Creates the hidden
    ``.paperwiki/`` directory if it does not yet exist. Returns the log
    path (mostly for tests and the CLI summary line).

    Raises ``ValueError`` on an empty/whitespace-only message so a
    mis-wired SKILL call fails loudly instead of writing a blank row.
    """
    stripped = message.strip()
    if not stripped:
        msg = "wiki-log message must be non-empty"
        raise ValueError(msg)
    log = wiki_log_path(vault_path)
    log.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    with log.open("a", encoding="utf-8") as fh:
        fh.write(f"- {stamp} {stripped}\n")
    return log
