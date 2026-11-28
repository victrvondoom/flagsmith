"""Snapshot, step through a plan, and roll back.

Every write is preceded by a snapshot of the states the plan touches. A failed
write rolls the flag back to that snapshot, so a half-applied rollout never
stays live.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from rollout_guard.client import FlagsmithClient, FlagsmithError, StateRef
from rollout_guard.plan import Plan, Step

SNAPSHOT_VERSION = 1


@dataclass(frozen=True)
class Change:
    ref: StateRef
    enabled: bool


def read_states(client: FlagsmithClient, plan: Plan) -> tuple[StateRef | None, dict[int, StateRef]]:
    """Read the states the plan can change, failing if an override is missing."""
    default = None
    if any(step.environment_default is not None for step in plan.steps):
        default = client.get_environment_default(plan.environment_key, plan.feature_id)
    overrides = client.get_segment_overrides(plan.environment_id, plan.feature_id)
    missing = [segment for segment in plan.segment_ids if segment not in overrides]
    if missing:
        raise FlagsmithError(
            "No segment override exists for segment(s) "
            f"{', '.join(map(str, missing))}. Create them in the dashboard first; "
            "this tool changes overrides, it does not create them."
        )
    return default, overrides


def plan_changes(
    plan: Plan, default: StateRef | None, overrides: dict[int, StateRef]
) -> list[tuple[Step, list[Change]]]:
    """Work out, step by step, which states actually change.

    Each step starts from the state the previous step left, so a step that
    doesn't change anything produces no writes.
    """
    current: dict[str, bool] = {}
    if default is not None:
        current[default.path] = default.enabled
    for ref in overrides.values():
        current[ref.path] = ref.enabled
    result: list[tuple[Step, list[Change]]] = []
    for step in plan.steps:
        changes: list[Change] = []
        if step.environment_default is not None and default is not None:
            changes.append(Change(default, step.environment_default))
        for segment in step.segments:
            changes.append(Change(overrides[segment.segment_id], segment.enabled))
        pending = [change for change in changes if current[change.ref.path] != change.enabled]
        for change in pending:
            current[change.ref.path] = change.enabled
        result.append((step, pending))
    return result


def snapshot_document(
    plan: Plan, default: StateRef | None, overrides: dict[int, StateRef]
) -> dict[str, Any]:
    refs = [default, *overrides.values()] if default else list(overrides.values())
    return {
        "version": SNAPSHOT_VERSION,
        "taken_at": datetime.now(UTC).isoformat(),
        "feature_id": plan.feature_id,
        "environment_id": plan.environment_id,
        "environment_key": plan.environment_key,
        "states": [
            {
                "id": ref.id,
                "path": ref.path,
                "segment_id": ref.segment_id,
                "enabled": ref.enabled,
            }
            for ref in refs
            if ref is not None
        ],
    }


def write_snapshot(directory: Path, document: dict[str, Any]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    path = directory / f"snapshot-{stamp}.json"
    path.write_text(json.dumps(document, indent=2) + "\n")
    return path


def load_snapshot(path: Path) -> dict[str, Any]:
    document: dict[str, Any] = json.loads(path.read_text())
    if document.get("version") != SNAPSHOT_VERSION:
        raise FlagsmithError(f"{path}: unsupported snapshot version.")
    return document


def restore(client: FlagsmithClient, snapshot: dict[str, Any]) -> list[str]:
    """Put every state in the snapshot back to the value it had."""
    lines = []
    for state in snapshot["states"]:
        ref = StateRef(
            id=state["id"],
            path=state["path"],
            enabled=state["enabled"],
            segment_id=state["segment_id"],
        )
        client.set_enabled(ref, ref.enabled)
        lines.append(f"restored {ref.label} to {ref.enabled}")
    return lines


def run(
    client: FlagsmithClient,
    plan: Plan,
    *,
    apply: bool,
    confirm: Callable[[str], bool],
    snapshot_dir: Path,
    report: Callable[[str], None],
) -> Path | None:
    """Apply a plan step by step. Without `apply`, only reports what would change.

    Returns the snapshot path when writes were made, otherwise None.
    """
    default, overrides = read_states(client, plan)
    steps = plan_changes(plan, default, overrides)

    if not apply:
        report("Dry run: nothing will be written. Pass --apply to change the flag.")
        for step, changes in steps:
            report(f"- {step.name}: " + (_describe(changes) if changes else "no change"))
        return None

    document = snapshot_document(plan, default, overrides)
    snapshot_path = write_snapshot(snapshot_dir, document)
    report(f"Snapshot saved: {snapshot_path}")

    try:
        for step, changes in steps:
            if not changes:
                report(f"- {step.name}: already in this state, skipping")
                continue
            if not confirm(f"Step '{step.name}': {_describe(changes)}. Continue?"):
                raise FlagsmithError("Stopped by operator; rolling back.")
            for change in changes:
                client.set_enabled(change.ref, change.enabled)
                report(f"  set {change.ref.label} to {change.enabled}")
            report(f"- {step.name}: done")
    except (FlagsmithError, OSError) as error:
        report(f"Rollout stopped: {error}")
        for line in restore(client, document):
            report(f"  {line}")
        report("Rolled back to the snapshot.")
        raise
    report(f"Rollout complete. Rollback any time with: rollout-guard rollback {snapshot_path}")
    return snapshot_path


def _describe(changes: list[Change]) -> str:
    return ", ".join(f"{change.ref.label} -> {change.enabled}" for change in changes)
