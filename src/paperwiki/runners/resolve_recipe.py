"""``paperwiki resolve-recipe`` — print the recipe path the digest should use.

Centralizes the recipe-resolution logic that used to live as inline bash in
the ``digest`` SKILL (Step 1). Moving it here makes the resolution order
testable and lets ``config.toml::default_recipe`` finally drive the choice —
previously the SKILL globbed ``$CONFIG_ROOT/recipes/<name>.yaml`` directly and
the ``default_recipe`` field was written by setup but never read, so a recipe
stored anywhere other than ``~/.config/paper-wiki/recipes/`` was unreachable.

Resolution order:

* **A name/path was given** (e.g. ``weekly`` or ``/abs/path.yaml``):
  explicit existing file → personal ``<config-root>/recipes/<name>.yaml`` →
  bundled ``<plugin-root>/recipes/<name>.yaml``. ``default_recipe`` is ignored
  because the user asked for a specific recipe.
* **No name** (bare ``/paper-wiki:digest``): ``config.toml::default_recipe``
  (if set and present) → personal ``<config-root>/recipes/daily.yaml`` →
  bundled ``<plugin-root>/recipes/daily-arxiv.yaml``.

The resolved absolute path is printed to stdout; a one-line WARN is sent to
stderr when the bundled template is used (no personal recipe yet).
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from loguru import logger

from paperwiki._internal.logging import configure_runner_logging
from paperwiki._internal.paths import resolve_paperwiki_home
from paperwiki.config.config_toml import read_config
from paperwiki.core.errors import UserError

app = typer.Typer(
    add_completion=False,
    help="Resolve and print the recipe path the digest SKILL should run.",
    no_args_is_help=False,
)

# Short names the digest SKILL accepts, mapped to bundled recipe stems.
RECIPE_ALIASES: dict[str, str] = {
    "weekly": "weekly-deep-dive",
    "bio": "biomedical-weekly",
    "biomedical": "biomedical-weekly",
}

_RECIPE_SUFFIXES = {".yaml", ".yml"}


def resolve_recipe_path(
    name: str | None,
    *,
    config_root: Path,
    default_recipe: Path | None,
    plugin_root: Path | None,
) -> Path:
    """Resolve the recipe path. See module docstring for the order.

    ``name`` is ``None`` for a bare digest invocation (use the default
    recipe) or a user-supplied recipe name / path otherwise. Raises
    :class:`UserError` when nothing resolves.
    """
    recipes_dir = config_root / "recipes"

    if name:
        explicit = Path(name).expanduser()
        if explicit.suffix in _RECIPE_SUFFIXES and explicit.is_file():
            return explicit
        stem = RECIPE_ALIASES.get(name, name)
        personal = recipes_dir / f"{stem}.yaml"
        if personal.is_file():
            return personal
        if plugin_root is not None:
            bundled = plugin_root / "recipes" / f"{stem}.yaml"
            if bundled.is_file():
                return bundled
        raise UserError(
            f"recipe '{name}' not found in {recipes_dir}/ or the bundled "
            "templates; run /paper-wiki:setup or pass an absolute recipe path."
        )

    # Bare invocation — honor the configured default first.
    if default_recipe is not None and default_recipe.is_file():
        return default_recipe
    personal = recipes_dir / "daily.yaml"
    if personal.is_file():
        return personal
    if plugin_root is not None:
        bundled = plugin_root / "recipes" / "daily-arxiv.yaml"
        if bundled.is_file():
            return bundled
    raise UserError(
        "no default recipe found: config.toml has no default_recipe, and "
        f"{recipes_dir}/daily.yaml is absent. Run /paper-wiki:setup."
    )


@app.command(name="resolve-recipe")
def main(
    name: Annotated[
        str | None,
        typer.Argument(
            help="Recipe name (daily / weekly / bio) or an absolute path. "
            "Omit for the configured default recipe.",
            show_default=False,
        ),
    ] = None,
    config_root: Annotated[
        Path | None,
        typer.Option(
            "--config-root",
            help="Override the config root (defaults to $PAPERWIKI_HOME / ~/.config/paper-wiki).",
            show_default=False,
        ),
    ] = None,
    plugin_root: Annotated[
        Path | None,
        typer.Option(
            "--plugin-root",
            envvar="CLAUDE_PLUGIN_ROOT",
            help="Plugin root that holds the bundled recipes/ templates.",
            show_default=False,
        ),
    ] = None,
    verbose: Annotated[
        bool,
        typer.Option("--verbose", "-v", help="Enable DEBUG-level logging."),
    ] = False,
) -> None:
    """Print the resolved recipe path to stdout (exit 0) or an error (exit 1)."""
    configure_runner_logging(verbose=verbose)
    root = config_root.expanduser() if config_root is not None else resolve_paperwiki_home()
    default_recipe = read_config().default_recipe
    plugin = plugin_root.expanduser() if plugin_root is not None else None
    try:
        path = resolve_recipe_path(
            name,
            config_root=root,
            default_recipe=default_recipe,
            plugin_root=plugin,
        )
    except UserError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(exc.exit_code) from exc
    if plugin is not None and _is_relative_to(path, plugin):
        typer.echo(
            f"WARN: using bundled template {path}; no personal recipe yet — run /paper-wiki:setup.",
            err=True,
        )
    typer.echo(str(path))
    logger.info("resolve_recipe.complete", name=name or "<default>", path=str(path))


def _is_relative_to(path: Path, base: Path) -> bool:
    """``Path.is_relative_to`` shim that never raises (py3.11 has it; be safe)."""
    try:
        path.relative_to(base)
    except ValueError:
        return False
    return True


if __name__ == "__main__":  # pragma: no cover - CLI entry
    app()


__all__ = ["RECIPE_ALIASES", "app", "main", "resolve_recipe_path"]
