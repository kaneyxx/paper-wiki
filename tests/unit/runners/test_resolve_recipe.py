"""Recipe-resolution tests for ``paperwiki resolve-recipe``.

The resolver centralizes what used to be inline bash in the digest SKILL.
The behavior that matters most here is the one that was previously broken:
a **bare** invocation must honor ``config.toml::default_recipe`` so a recipe
stored anywhere (notably inside the vault's ``.paperwiki/recipes/``) is
reachable — the old SKILL only ever globbed ``<config-root>/recipes/``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from paperwiki.core.errors import UserError
from paperwiki.runners.resolve_recipe import resolve_recipe_path


def _touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("name: stub\n", encoding="utf-8")
    return path


# --- named / explicit invocations ------------------------------------------


def test_explicit_absolute_path_wins(tmp_path: Path) -> None:
    recipe = _touch(tmp_path / "anywhere" / "custom.yaml")
    got = resolve_recipe_path(
        str(recipe), config_root=tmp_path / "cfg", default_recipe=None, plugin_root=None
    )
    assert got == recipe


def test_named_recipe_in_config_root(tmp_path: Path) -> None:
    cfg = tmp_path / "cfg"
    recipe = _touch(cfg / "recipes" / "weekly-deep-dive.yaml")
    got = resolve_recipe_path(
        "weekly-deep-dive", config_root=cfg, default_recipe=None, plugin_root=None
    )
    assert got == recipe


def test_alias_maps_weekly_to_deep_dive(tmp_path: Path) -> None:
    cfg = tmp_path / "cfg"
    recipe = _touch(cfg / "recipes" / "weekly-deep-dive.yaml")
    got = resolve_recipe_path("weekly", config_root=cfg, default_recipe=None, plugin_root=None)
    assert got == recipe


def test_named_falls_back_to_bundled(tmp_path: Path) -> None:
    cfg = tmp_path / "cfg"
    plugin = tmp_path / "plugin"
    bundled = _touch(plugin / "recipes" / "biomedical-weekly.yaml")
    got = resolve_recipe_path("bio", config_root=cfg, default_recipe=None, plugin_root=plugin)
    assert got == bundled


def test_named_not_found_raises(tmp_path: Path) -> None:
    with pytest.raises(UserError, match="not found"):
        resolve_recipe_path(
            "nope", config_root=tmp_path / "cfg", default_recipe=None, plugin_root=tmp_path / "p"
        )


def test_default_recipe_ignored_for_named(tmp_path: Path) -> None:
    """A specific name must not be hijacked by the configured default."""
    cfg = tmp_path / "cfg"
    named = _touch(cfg / "recipes" / "weekly-deep-dive.yaml")
    default = _touch(tmp_path / "vault" / ".paperwiki" / "recipes" / "daily.yaml")
    got = resolve_recipe_path("weekly", config_root=cfg, default_recipe=default, plugin_root=None)
    assert got == named


# --- bare invocation (the default) ------------------------------------------


def test_bare_prefers_default_recipe(tmp_path: Path) -> None:
    """The previously-dead default_recipe field now drives the bare case."""
    cfg = tmp_path / "cfg"
    _touch(cfg / "recipes" / "daily.yaml")  # present, but should NOT win
    default = _touch(tmp_path / "vault" / ".paperwiki" / "recipes" / "daily.yaml")
    got = resolve_recipe_path(None, config_root=cfg, default_recipe=default, plugin_root=None)
    assert got == default


def test_bare_default_recipe_in_vault(tmp_path: Path) -> None:
    """The whole point: a recipe stored inside the vault resolves."""
    vault_recipe = _touch(tmp_path / "Paper-Wiki" / ".paperwiki" / "recipes" / "daily.yaml")
    got = resolve_recipe_path(
        None, config_root=tmp_path / "cfg", default_recipe=vault_recipe, plugin_root=None
    )
    assert got == vault_recipe


def test_bare_falls_back_to_config_root_daily(tmp_path: Path) -> None:
    cfg = tmp_path / "cfg"
    daily = _touch(cfg / "recipes" / "daily.yaml")
    got = resolve_recipe_path(None, config_root=cfg, default_recipe=None, plugin_root=None)
    assert got == daily


def test_bare_falls_back_to_bundled(tmp_path: Path) -> None:
    cfg = tmp_path / "cfg"
    plugin = tmp_path / "plugin"
    bundled = _touch(plugin / "recipes" / "daily-arxiv.yaml")
    got = resolve_recipe_path(None, config_root=cfg, default_recipe=None, plugin_root=plugin)
    assert got == bundled


def test_bare_stale_default_recipe_falls_through(tmp_path: Path) -> None:
    """A default_recipe pointing at a deleted file must not win."""
    cfg = tmp_path / "cfg"
    daily = _touch(cfg / "recipes" / "daily.yaml")
    missing = tmp_path / "vault" / ".paperwiki" / "recipes" / "gone.yaml"
    got = resolve_recipe_path(None, config_root=cfg, default_recipe=missing, plugin_root=None)
    assert got == daily


def test_bare_nothing_raises(tmp_path: Path) -> None:
    with pytest.raises(UserError, match="no default recipe"):
        resolve_recipe_path(
            None, config_root=tmp_path / "cfg", default_recipe=None, plugin_root=tmp_path / "p"
        )
