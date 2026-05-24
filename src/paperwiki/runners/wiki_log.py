"""``paperwiki wiki-log`` — append one line to the vault's wiki audit log.

The wiki SKILLs (``wiki-ingest`` / ``wiki-compile`` / ``wiki-lint``) call
this after an operation so the chronicle stays current. The line lands at
``<vault>/.paperwiki/wiki-log.md`` — a hidden, Obsidian-invisible path
(see :mod:`paperwiki._internal.wiki_log`). The timestamp is added by the
runner; callers pass only the human-readable message.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from loguru import logger

from paperwiki._internal.logging import configure_runner_logging
from paperwiki._internal.wiki_log import append_wiki_log
from paperwiki.config.vault_resolver import resolve_vault
from paperwiki.core.errors import UserError

app = typer.Typer(
    add_completion=False,
    help="Append one timestamped line to the vault's hidden wiki audit log.",
    no_args_is_help=True,
)


@app.command(name="wiki-log")
def main(
    message: Annotated[
        str,
        typer.Argument(
            help="The audit line to record, e.g. 'wiki-ingest arxiv:2401.1 -> 2 concepts'.",
        ),
    ],
    vault: Annotated[
        Path | None,
        typer.Option(
            "--vault",
            help=(
                "Path to the vault that owns the log. Optional (Task 9.216 / "
                "D-V) — falls back to $PAPERWIKI_DEFAULT_VAULT, then "
                "~/.config/paper-wiki/config.toml::default_vault."
            ),
            show_default=False,
        ),
    ] = None,
    verbose: Annotated[
        bool,
        typer.Option("--verbose", "-v", help="Enable DEBUG-level logging."),
    ] = False,
) -> None:
    """Append a timestamped line to ``<vault>/.paperwiki/wiki-log.md`` and exit 0."""
    configure_runner_logging(verbose=verbose)
    if vault is None:
        try:
            vault = resolve_vault(None)
        except UserError as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(exc.exit_code) from exc
    try:
        log_path = append_wiki_log(vault.expanduser(), message)
    except ValueError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"logged -> {log_path}")
    logger.info("wiki_log.complete", vault=str(vault), message=message)


if __name__ == "__main__":  # pragma: no cover - CLI entry
    app()


__all__ = ["app", "main"]
