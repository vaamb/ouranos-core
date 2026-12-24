"""Copy the payload snapshots from a Gaia checkout into `payloads/`.

Usage: uv run python -m tests.contracts.gaia.sync_payloads <path-to-gaia>

The snapshots are taken as they are in the checkout, whatever its branch. To
regenerate them, run `uv run python -m tests.contract.snapshots` in Gaia first.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys


PAYLOADS_DIR = Path(__file__).parent / "payloads"


def sync_payloads(source_dir: Path, target_dir: Path) -> list[str]:
    """Make `target_dir` mirror the snapshots in `source_dir`.

    :return: A description of each change made.
    """
    # Reading as text ignores the line endings, which depend on the git config
    source = {path.name: path.read_text("utf-8") for path in source_dir.glob("*.json")}
    if not source:
        # Don't remove every payload because of a wrong path
        raise FileNotFoundError(f"No payload found in '{source_dir}'")
    target = {path.name: path.read_text("utf-8") for path in target_dir.glob("*.json")}

    changes: list[str] = []
    for name, content in sorted(source.items()):
        if target.get(name) == content:
            continue
        (target_dir / name).write_text(content, "utf-8", newline="\n")
        changes.append(f"{'Updated' if name in target else 'Added'} {name}")
    for name in sorted(target.keys() - source.keys()):
        (target_dir / name).unlink()
        changes.append(f"Removed {name}")
    return changes


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Copy the payload snapshots from a Gaia checkout.")
    parser.add_argument("gaia_dir", type=Path, help="path to the Gaia checkout")
    args = parser.parse_args()

    try:
        changes = sync_payloads(
            args.gaia_dir / "tests" / "contract" / "payloads", PAYLOADS_DIR)
    except FileNotFoundError as e:
        sys.exit(str(e))
    print("\n".join(changes) or "Payloads already up to date")


if __name__ == "__main__":
    main()
