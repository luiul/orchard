"""Rung 1, the catalog: parse `pi --list-models` into structured records.

The output is a fixed-width table (`provider  model  context  max-out
thinking  images`). Parse the provider and four trailing metadata columns;
model IDs between them can contain spaces. The router catalog comes from
`models.json`. Pi is called fresh with offline catalog refresh disabled.
"""

from __future__ import annotations

import subprocess

from pi_model_sync.ladder import CatalogEntry


class CatalogError(Exception):
    """`pi --list-models` failed or parsed to nothing."""


def parse_catalog(text: str) -> list[CatalogEntry]:
    """Parse `pi --list-models` output. Header line is skipped."""
    entries: list[CatalogEntry] = []
    for line in text.splitlines():
        if not line.strip() or line.startswith("provider"):
            continue
        parts = line.split()
        if len(parts) < 6:
            continue
        provider = parts[0]
        model = " ".join(parts[1:-4])
        context, max_out, thinking, images = parts[-4:]
        entries.append(
            CatalogEntry(
                provider=provider, id=model, context=context, max_out=max_out, thinking=thinking, images=images
            )
        )
    return entries


def load_catalog() -> list[CatalogEntry]:
    """Run `pi --list-models` and parse it."""
    try:
        proc = subprocess.run(
            ["pi", "--offline", "--no-extensions", "--no-approve", "--list-models"],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as e:
        raise CatalogError(f"pi catalog command failed: {e}") from e
    if proc.returncode != 0:
        raise CatalogError(f"pi --list-models failed (exit {proc.returncode}): {proc.stderr.strip()}")
    entries = parse_catalog(proc.stdout)
    if not entries:
        raise CatalogError(f"pi --list-models produced no rows (exit {proc.returncode}): {proc.stderr.strip()}")
    return entries
