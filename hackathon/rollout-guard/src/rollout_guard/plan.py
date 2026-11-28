"""Rollout plans: which flag to change, in which environment, in what steps."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from rollout_guard.client import FlagsmithError


@dataclass(frozen=True)
class SegmentChange:
    segment_id: int
    enabled: bool


@dataclass(frozen=True)
class Step:
    name: str
    environment_default: bool | None = None
    segments: tuple[SegmentChange, ...] = ()


@dataclass(frozen=True)
class Plan:
    feature_id: int
    environment_id: int
    environment_key: str
    steps: tuple[Step, ...] = field(default=())

    @property
    def segment_ids(self) -> tuple[int, ...]:
        return tuple(sorted({change.segment_id for step in self.steps for change in step.segments}))


def _require(mapping: dict[str, Any], key: str, kind: type, where: str) -> Any:
    value = mapping.get(key)
    # bool is a subclass of int, so reject it wherever an int is expected.
    if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
        raise FlagsmithError(f"{where}: '{key}' must be {kind.__name__}.")
    return value


def _parse_step(raw: Any, index: int) -> Step:
    where = f"steps[{index}]"
    if not isinstance(raw, dict):
        raise FlagsmithError(f"{where}: must be a mapping.")
    name = _require(raw, "name", str, where)
    default = raw.get("environment_default")
    if default is not None and not isinstance(default, bool):
        raise FlagsmithError(f"{where}: 'environment_default' must be true or false.")
    segments = []
    for position, change in enumerate(raw.get("segments", [])):
        change_where = f"{where}.segments[{position}]"
        if not isinstance(change, dict):
            raise FlagsmithError(f"{change_where}: must be a mapping.")
        segments.append(
            SegmentChange(
                segment_id=_require(change, "segment_id", int, change_where),
                enabled=_require(change, "enabled", bool, change_where),
            )
        )
    if default is None and not segments:
        raise FlagsmithError(f"{where}: changes nothing; set a default or segments.")
    return Step(name=name, environment_default=default, segments=tuple(segments))


def load_plan(path: Path) -> Plan:
    try:
        raw = yaml.safe_load(path.read_text())
    except yaml.YAMLError as error:
        raise FlagsmithError(f"{path}: invalid YAML: {error}") from error
    if not isinstance(raw, dict):
        raise FlagsmithError(f"{path}: the plan must be a mapping.")
    steps = raw.get("steps")
    if not isinstance(steps, list) or not steps:
        raise FlagsmithError(f"{path}: 'steps' must be a non-empty list.")
    return Plan(
        feature_id=_require(raw, "feature_id", int, str(path)),
        environment_id=_require(raw, "environment_id", int, str(path)),
        environment_key=_require(raw, "environment_key", str, str(path)),
        steps=tuple(_parse_step(step, index) for index, step in enumerate(steps)),
    )
