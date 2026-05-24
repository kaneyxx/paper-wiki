"""Wiki-operation audit-log tests.

The wiki-log is a vault-bound markdown chronicle that the wiki SKILLs
append to after each operation. It lives under
``<vault>/.paperwiki/wiki-log.md`` so the leading-dot directory keeps it
out of Obsidian's note index, search, and graph view — the same
``.paperwiki/`` namespace as the run-status and dedup ledgers.

These tests pin the two guarantees that matter:

* the log path is **hidden** (under a leading-dot directory, never the
  visible ``Wiki/`` note tree) — this is the whole reason the file moved
  off ``Wiki/_log.md``;
* the append is additive and timestamped.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from paperwiki._internal.wiki_log import (
    WIKI_LOG_DIR,
    WIKI_LOG_FILE,
    append_wiki_log,
    wiki_log_path,
)

_LINE_RE = re.compile(r"^- \d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z .+$")


def test_log_path_is_hidden(tmp_path: Path) -> None:
    path = wiki_log_path(tmp_path)
    assert path == tmp_path / ".paperwiki" / "wiki-log.md"
    # The whole point of the move: the parent dir is dot-hidden so
    # Obsidian skips it, and it is NOT under the visible Wiki/ note tree.
    assert path.parent.name.startswith(".")
    assert WIKI_LOG_DIR == ".paperwiki"
    assert WIKI_LOG_FILE == "wiki-log.md"
    assert "Wiki" not in path.parts


def test_append_creates_hidden_dir_and_file(tmp_path: Path) -> None:
    assert not (tmp_path / ".paperwiki").exists()
    returned = append_wiki_log(tmp_path, "wiki-ingest arxiv:2401.00001 -> 2 concepts updated")
    assert returned == wiki_log_path(tmp_path)
    assert returned.is_file()
    assert (tmp_path / ".paperwiki").is_dir()


def test_append_is_additive(tmp_path: Path) -> None:
    append_wiki_log(tmp_path, "wiki-ingest arxiv:1 -> 1 concept updated")
    append_wiki_log(tmp_path, "wiki-compile -> 3 concepts, 10 sources")
    lines = [ln for ln in wiki_log_path(tmp_path).read_text(encoding="utf-8").splitlines() if ln]
    assert len(lines) == 2


def test_line_format_has_iso_timestamp_and_message(tmp_path: Path) -> None:
    append_wiki_log(tmp_path, "wiki-lint -> 0 findings")
    line = wiki_log_path(tmp_path).read_text(encoding="utf-8").strip()
    assert _LINE_RE.match(line), line
    assert line.endswith("wiki-lint -> 0 findings")


@pytest.mark.parametrize("bad", ["", "   ", "\n\t"])
def test_empty_message_rejected(tmp_path: Path, bad: str) -> None:
    with pytest.raises(ValueError, match="non-empty"):
        append_wiki_log(tmp_path, bad)
    # A rejected call must not create the log file.
    assert not wiki_log_path(tmp_path).exists()
