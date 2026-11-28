"""Behaviour tests against an in-memory fake of the Flagsmith endpoints."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from rollout_guard import rollout
from rollout_guard.client import FlagsmithClient, FlagsmithError
from rollout_guard.plan import Plan, load_plan

TOKEN = "test-token-do-not-print"
ENV_KEY = "env-key"
FEATURE_ID = 12
ENV_ID = 3
SEGMENT_A = 5
SEGMENT_B = 6


class FakeFlagsmith:
    """Holds one flag: an environment default and two segment overrides."""

    def __init__(self, fail_patch_number: int | None = None) -> None:
        self.states: dict[int, bool] = {1: False, 2: False, 3: False}
        self.patches: list[tuple[str, bool]] = []
        self.fail_patch_number = fail_patch_number
        self.overrides_present = [SEGMENT_A, SEGMENT_B]

    def _paths(self) -> dict[str, int]:
        return {
            f"/api/v1/environments/{ENV_KEY}/featurestates/1/": 1,
            "/api/v1/features/featurestates/2/": 2,
            "/api/v1/features/featurestates/3/": 3,
        }

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == f"Api-Key {TOKEN}"
        path = request.url.path
        if request.method == "GET" and path == f"/api/v1/environments/{ENV_KEY}/featurestates/":
            return httpx.Response(
                200,
                json={"results": [{"id": 1, "feature": FEATURE_ID, "enabled": self.states[1]}]},
            )
        if request.method == "GET" and path == "/api/v1/features/featurestates/":
            results = [
                {
                    "id": state_id,
                    "enabled": self.states[state_id],
                    "feature_segment": {"segment": segment, "priority": 0},
                }
                for state_id, segment in ((2, SEGMENT_A), (3, SEGMENT_B))
                if segment in self.overrides_present
            ]
            return httpx.Response(200, json={"results": results})
        if request.method == "PATCH" and path in self._paths():
            enabled = json.loads(request.content)["enabled"]
            self.patches.append((path, enabled))
            if self.fail_patch_number == len(self.patches):
                return httpx.Response(500, text="boom")
            self.states[self._paths()[path]] = enabled
            return httpx.Response(200, json={})
        return httpx.Response(404, text=f"no route {request.method} {path}")

    def client(self) -> FlagsmithClient:
        return FlagsmithClient(
            "http://fake/api/v1", TOKEN, transport=httpx.MockTransport(self.handler)
        )


def _plan(steps: list[dict[str, Any]], directory: Path) -> Plan:
    return load_plan_from_dict(
        {
            "feature_id": FEATURE_ID,
            "environment_id": ENV_ID,
            "environment_key": ENV_KEY,
            "steps": steps,
        },
        directory / "plan.yaml",
    )


def load_plan_from_dict(data: dict[str, Any], path: Path) -> Plan:
    import yaml

    path.write_text(yaml.safe_dump(data))
    return load_plan(path)


ROLLOUT_STEPS = [
    {"name": "staff", "segments": [{"segment_id": SEGMENT_A, "enabled": True}]},
    {
        "name": "everyone",
        "environment_default": True,
        "segments": [{"segment_id": SEGMENT_B, "enabled": True}],
    },
]


def _run(
    fake: FakeFlagsmith,
    plan: Plan,
    tmp_path: Path,
    *,
    apply: bool,
    answers: list[bool] | None = None,
) -> tuple[list[str], Path | None]:
    lines: list[str] = []
    replies = iter(answers or [])
    with fake.client() as client:
        snapshot = rollout.run(
            client,
            plan,
            apply=apply,
            confirm=lambda _prompt: next(replies, True),
            snapshot_dir=tmp_path / "snapshots",
            report=lines.append,
        )
    return lines, snapshot


def test_load_plan__boolean_feature_id__raises_flagsmith_error(tmp_path: Path) -> None:
    # Given a plan whose feature id is a boolean, which YAML would accept as an int
    path = tmp_path / "plan.yaml"
    path.write_text(
        "feature_id: true\nenvironment_id: 3\nenvironment_key: k\n"
        "steps:\n  - name: s\n    segments: [{segment_id: 5, enabled: true}]\n"
    )

    # When / Then loading it fails
    with pytest.raises(FlagsmithError, match="feature_id"):
        load_plan(path)


def test_load_plan__step_without_changes__raises_flagsmith_error(tmp_path: Path) -> None:
    # Given a step that changes nothing
    # When / Then loading it is refused
    with pytest.raises(FlagsmithError, match="changes nothing"):
        _plan([{"name": "empty"}], tmp_path)


def test_plan_changes__step_repeating_current_state__produces_no_write(tmp_path: Path) -> None:
    # Given a plan whose second step leaves segment A as the first step set it
    plan = _plan(
        [
            {"name": "on", "segments": [{"segment_id": SEGMENT_A, "enabled": True}]},
            {"name": "still on", "segments": [{"segment_id": SEGMENT_A, "enabled": True}]},
        ],
        tmp_path,
    )
    from rollout_guard.client import StateRef

    overrides = {SEGMENT_A: StateRef(id=2, path="/p/2/", enabled=False, segment_id=SEGMENT_A)}

    # When changes are planned
    steps = rollout.plan_changes(plan, None, overrides)

    # Then only the first step writes
    assert [len(changes) for _, changes in steps] == [1, 0]


def test_run__dry_run__writes_nothing_and_saves_no_snapshot(tmp_path: Path) -> None:
    # Given a fake flag and a plan
    fake = FakeFlagsmith()
    plan = _plan(ROLLOUT_STEPS, tmp_path)

    # When the plan runs without --apply
    lines, snapshot = _run(fake, plan, tmp_path, apply=False)

    # Then nothing is written and no snapshot is taken
    assert fake.patches == []
    assert snapshot is None
    assert not (tmp_path / "snapshots").exists()
    assert any("Dry run" in line for line in lines)


def test_run__apply__changes_states_in_order_and_keeps_snapshot(tmp_path: Path) -> None:
    # Given a fake flag and a plan
    fake = FakeFlagsmith()
    plan = _plan(ROLLOUT_STEPS, tmp_path)

    # When the plan is applied
    lines, snapshot = _run(fake, plan, tmp_path, apply=True)

    # Then writes happen in step order and a snapshot is kept

    assert fake.patches == [
        ("/api/v1/features/featurestates/2/", True),
        ("/api/v1/environments/env-key/featurestates/1/", True),
        ("/api/v1/features/featurestates/3/", True),
    ]
    assert snapshot is not None and snapshot.exists()
    document = json.loads(snapshot.read_text())
    assert {state["enabled"] for state in document["states"]} == {False}
    assert any("Rollout complete" in line for line in lines)


def test_run__operator_declines_second_step__rolls_back_first_step(tmp_path: Path) -> None:
    # Given a fake flag and a plan
    fake = FakeFlagsmith()
    plan = _plan(ROLLOUT_STEPS, tmp_path)

    # When the operator accepts step one and declines step two
    # Then the rollout stops and step one is rolled back
    with pytest.raises(FlagsmithError, match="Stopped by operator"):
        _run(fake, plan, tmp_path, apply=True, answers=[True, False])

    assert fake.states == {1: False, 2: False, 3: False}


def test_run__write_fails_mid_rollout__rolls_back_and_raises(tmp_path: Path) -> None:
    # Given the third write fails after two succeeded
    fake = FakeFlagsmith(fail_patch_number=3)
    plan = _plan(ROLLOUT_STEPS, tmp_path)

    # When the rollout runs
    with pytest.raises(FlagsmithError, match="HTTP 500"):
        _run(fake, plan, tmp_path, apply=True)

    # Then every state is back where the snapshot had it
    assert fake.states == {1: False, 2: False, 3: False}


def test_run__missing_segment_override__fails_before_writing(tmp_path: Path) -> None:
    # Given segment B has no override in Flagsmith
    fake = FakeFlagsmith()
    fake.overrides_present = [SEGMENT_A]
    plan = _plan(ROLLOUT_STEPS, tmp_path)

    # When the plan is applied
    # Then it fails and nothing is written
    with pytest.raises(FlagsmithError, match=f"segment\\(s\\) {SEGMENT_B}"):
        _run(fake, plan, tmp_path, apply=True)

    assert fake.patches == []


def test_rollback__snapshot_taken_before_rollout__restores_original_states(tmp_path: Path) -> None:
    # Given a rollout that succeeded and left the flag on
    fake = FakeFlagsmith()
    _, snapshot = _run(fake, _plan(ROLLOUT_STEPS, tmp_path), tmp_path, apply=True)
    assert snapshot is not None
    assert fake.states[2] is True

    # When the snapshot is restored
    with fake.client() as client:
        rollout.restore(client, rollout.load_snapshot(snapshot))

    # Then the flag is back to its original states
    assert fake.states == {1: False, 2: False, 3: False}


def test_main__missing_token__exits_with_usage_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Given no FLAGSMITH_TOKEN in the environment
    from rollout_guard.cli import main

    monkeypatch.delenv("FLAGSMITH_TOKEN", raising=False)

    # When the CLI runs
    # Then it exits with a usage error that names the variable
    assert main(["run", str(tmp_path / "plan.yaml")]) == 2
    assert "FLAGSMITH_TOKEN" in capsys.readouterr().err
