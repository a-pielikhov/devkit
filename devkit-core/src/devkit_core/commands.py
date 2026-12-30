from __future__ import annotations

import importlib
import json
import re
import subprocess
import sys
from importlib.metadata import entry_points, packages_distributions
from pathlib import Path
from typing import Any

import typer

from .discovery import discover_plugins
from .output import print_error
from .spinner import run_with_spinner

BUILTIN_PACKAGES = frozenset({"devkit-core", "devkit-git", "devkit-net", "devkit-file", "devkit-encode"})

_VALID_PACKAGE_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9._-]*[A-Za-z0-9])?$")


def _validate_package_name(package: str) -> None:
    if not _VALID_PACKAGE_RE.match(package):
        print_error(
            f"Invalid package name: {package!r}. "
            "Package names must contain only letters, digits, hyphens, underscores, and dots."
        )
        raise typer.Exit(1)


def _detect_install_method() -> str:
    """Return 'pipx' when running from a pipx-managed venv, otherwise 'pip'.

    pipx writes pipx_metadata.json into every venv it manages, wherever
    PIPX_HOME is. pipx venvs have no pip of their own, so the distinction matters.
    """
    return "pipx" if (Path(sys.prefix) / "pipx_metadata.json").exists() else "pip"


def install(
    package: str = typer.Argument(..., help="PyPI package name to install"),
) -> None:
    """Install a devkit extension from PyPI."""
    _validate_package_name(package)
    method = _detect_install_method()

    def _do_install() -> None:
        if method == "pipx":
            result = subprocess.run(
                ["pipx", "inject", "devkit-cli", package],
                capture_output=True,
                text=True,
            )
        else:
            result = subprocess.run(
                [sys.executable, "-m", "pip", "install", package],
                capture_output=True,
                text=True,
            )
        if result.returncode != 0:
            stderr = result.stderr.lower()
            if "no matching distribution" in stderr or "not found" in stderr:
                print_error(f"{package!r} is not found on PyPI")
                raise typer.Exit(1)
            print_error(f"Install failed:\n{result.stderr.strip()}")
            raise typer.Exit(2)

    run_with_spinner(_do_install, label=f"Installing {package}...")

    importlib.invalidate_caches()
    eps = entry_points(group="devkit.commands")
    new_groups = [ep for ep in eps if ep.dist is not None and ep.dist.name == package]

    if not new_groups:
        undo = (
            ["pipx", "uninject", "devkit-cli", package]
            if method == "pipx"
            else [sys.executable, "-m", "pip", "uninstall", "-y", package]
        )
        subprocess.run(undo, capture_output=True)
        print_error(f"{package!r} is not a valid devkit extension (no devkit.commands entry point found)")
        raise typer.Exit(1)

    typer.echo("Installed command groups:")
    for ep in new_groups:
        typer.echo(f"  {ep.name}")


def uninstall(
    package: str = typer.Argument(..., help="Package name to uninstall"),
) -> None:
    """Uninstall a devkit extension."""
    _validate_package_name(package)
    if package in BUILTIN_PACKAGES:
        print_error(f"{package!r} is a built-in package and cannot be uninstalled")
        raise typer.Exit(1)

    dist_map = packages_distributions()
    installed = {pkg for pkgs in dist_map.values() for pkg in pkgs}
    if package not in installed:
        print_error(f"{package!r} is not currently installed")
        raise typer.Exit(1)

    if not typer.confirm(f"Uninstall {package!r}?"):
        raise typer.Exit(0)

    method = _detect_install_method()

    def _do_uninstall() -> None:
        if method == "pipx":
            result = subprocess.run(
                ["pipx", "uninject", "devkit-cli", package],
                capture_output=True,
                text=True,
            )
        else:
            result = subprocess.run(
                [sys.executable, "-m", "pip", "uninstall", "-y", package],
                capture_output=True,
                text=True,
            )
        if result.returncode != 0:
            print_error(f"Uninstall failed:\n{result.stderr.strip()}")
            raise typer.Exit(2)

    run_with_spinner(_do_uninstall, label=f"Uninstalling {package}...")
    typer.echo(f"Uninstalled {package!r}")


def list_extensions(
    json_: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
) -> None:
    """List all installed command groups."""
    from rich.box import HEAVY_HEAD
    from rich.console import Console
    from rich.table import Table
    from rich.text import Text

    groups = discover_plugins()
    eps = entry_points(group="devkit.commands")

    ep_by_name: dict[str, Any] = {ep.name: ep for ep in eps}

    rows: list[dict[str, str]] = []
    for group in groups:
        ep = ep_by_name.get(group.name)
        pkg = ep.dist.name if ep and ep.dist else "unknown"
        version = ep.dist.version if ep and ep.dist else "unknown"
        kind = "built-in" if pkg in BUILTIN_PACKAGES else "extension"
        rows.append({"group": group.name, "package": pkg, "version": version, "type": kind})

    if json_:
        typer.echo(json.dumps(rows))
        return

    # border_style: rgba(112,128,144,0.55) on black = #3e464f
    table = Table(
        show_header=True,
        header_style="bold #e0e0e0",
        border_style="#3e464f",
        box=HEAVY_HEAD,
        pad_edge=False,
        padding=(0, 1),
    )
    table.add_column("Group")
    table.add_column("Package")
    table.add_column("Version")
    table.add_column("Type")

    for r in rows:
        # steel for built-in, moon for extension — matching .steel / .moon classes
        type_style = "#708090" if r["type"] == "built-in" else "#e0e0e0"
        table.add_row(
            Text(r["group"], style="bold #dc143c"),
            Text(r["package"], style="#e0e0e0"),
            Text(r["version"], style="#ffd700"),
            Text(r["type"], style=type_style),
        )

    console = Console()
    console.print(table)

    # Footer: all dim (50% moon), dots dim2 (32% moon). NOT gold for numbers.
    n_total = len(rows)
    n_builtin = sum(1 for r in rows if r["type"] == "built-in")
    n_ext = n_total - n_builtin
    footer = Text(f"  {n_total} groups", style="#707070")
    footer.append(" · ", style="#474747")
    footer.append(f"{n_builtin} built-in", style="#707070")
    footer.append(" · ", style="#474747")
    footer.append(f"{n_ext} extension", style="#707070")
    if n_ext != 1:
        footer.append("s", style="#707070")
    console.print(footer)
