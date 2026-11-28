"""Command line: `rollout-guard run PLAN` and `rollout-guard rollback SNAPSHOT`.

Both commands are dry-runs unless `--apply` is given. The API token is read from
FLAGSMITH_TOKEN and is never printed.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import httpx

from rollout_guard import rollout
from rollout_guard.client import FlagsmithClient, FlagsmithError
from rollout_guard.plan import load_plan

DEFAULT_API_URL = "http://localhost:8000/api/v1"
DEFAULT_SNAPSHOT_DIR = Path("snapshots")


def _confirm(prompt: str, assume_yes: bool) -> bool:
    if assume_yes:
        return True
    try:
        return input(f"{prompt} [y/N] ").strip().lower() in {"y", "yes"}
    except EOFError:
        return False


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rollout-guard",
        description="Roll a Flagsmith flag out in steps, with a snapshot to roll back to.",
    )
    parser.add_argument(
        "--api-url",
        default=os.environ.get("FLAGSMITH_API_URL", DEFAULT_API_URL),
        help="Flagsmith API base URL (default: %(default)s, or $FLAGSMITH_API_URL).",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="Apply a rollout plan step by step.")
    run.add_argument("plan", type=Path, help="Path to the rollout plan (YAML).")
    run.add_argument("--apply", action="store_true", help="Write changes. Default is a dry run.")
    run.add_argument("--yes", action="store_true", help="Don't ask before each step.")
    run.add_argument(
        "--snapshot-dir",
        type=Path,
        default=DEFAULT_SNAPSHOT_DIR,
        help="Where snapshots are written (default: %(default)s).",
    )

    rollback = commands.add_parser("rollback", help="Restore the states in a snapshot.")
    rollback.add_argument("snapshot", type=Path, help="Snapshot written by `run --apply`.")
    rollback.add_argument(
        "--apply", action="store_true", help="Write changes. Default is a dry run."
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    token = os.environ.get("FLAGSMITH_TOKEN")
    if not token:
        print("Set FLAGSMITH_TOKEN to an API key for your Flagsmith instance.", file=sys.stderr)
        return 2

    try:
        with FlagsmithClient(args.api_url, token) as client:
            if args.command == "run":
                plan = load_plan(args.plan)
                rollout.run(
                    client,
                    plan,
                    apply=args.apply,
                    confirm=lambda prompt: _confirm(prompt, args.yes),
                    snapshot_dir=args.snapshot_dir,
                    report=print,
                )
            else:
                snapshot = rollout.load_snapshot(args.snapshot)
                if not args.apply:
                    print("Dry run: nothing will be written. Pass --apply to roll back.")
                    for state in snapshot["states"]:
                        label = (
                            "environment default"
                            if state["segment_id"] is None
                            else f"segment {state['segment_id']}"
                        )
                        print(f"- would restore {label} to {state['enabled']}")
                    return 0
                for line in rollout.restore(client, snapshot):
                    print(line)
                print("Rolled back.")
    except httpx.HTTPError as error:
        print(f"error: could not reach Flagsmith at {args.api_url}: {error}", file=sys.stderr)
        return 1
    except (FlagsmithError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
