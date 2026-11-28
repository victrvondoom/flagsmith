"""Thin client for the Flagsmith endpoints that flag rollouts need.

Only endpoints that exist in the open-source API are used. Change requests are
not among them: their HTTP endpoints ship in the enterprise `workflows_logic`
module, so this tool writes directly and relies on snapshots for safety.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Self

import httpx


class FlagsmithError(RuntimeError):
    """An API call failed, or the account state doesn't match the plan."""


@dataclass(frozen=True)
class StateRef:
    """One feature state the plan may change, addressed by the path to PATCH it."""

    id: int
    path: str
    enabled: bool
    segment_id: int | None = None

    @property
    def label(self) -> str:
        return "environment default" if self.segment_id is None else f"segment {self.segment_id}"


def _results(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, dict):
        return list(payload.get("results", []))
    return list(payload)


def _nested_id(value: Any) -> int | None:
    if isinstance(value, dict):
        value = value.get("id")
    return value if isinstance(value, int) else None


class FlagsmithClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        # The token is only ever sent as a header; it is never logged or printed.
        self._http = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Api-Key {token}", "Accept": "application/json"},
            timeout=10.0,
            transport=transport,
        )

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self._http.close()

    def _check(self, response: httpx.Response, action: str) -> Any:
        if response.is_error:
            raise FlagsmithError(
                f"{action} failed with HTTP {response.status_code}: {response.text[:200]}"
            )
        return response.json() if response.content else None

    def get_environment_default(self, environment_key: str, feature_id: int) -> StateRef:
        response = self._http.get(
            f"/environments/{environment_key}/featurestates/",
            params={"feature": feature_id},
        )
        matches = [
            state
            for state in _results(self._check(response, "Reading environment default"))
            if _nested_id(state.get("feature")) == feature_id
        ]
        if not matches:
            raise FlagsmithError(
                f"Feature {feature_id} has no state in environment {environment_key}."
            )
        state = matches[0]
        return StateRef(
            id=state["id"],
            path=f"/environments/{environment_key}/featurestates/{state['id']}/",
            enabled=bool(state["enabled"]),
        )

    def get_segment_overrides(self, environment_id: int, feature_id: int) -> dict[int, StateRef]:
        response = self._http.get(
            "/features/featurestates/",
            params={"environment": environment_id, "feature": feature_id},
        )
        overrides: dict[int, StateRef] = {}
        for state in _results(self._check(response, "Reading segment overrides")):
            feature_segment = state.get("feature_segment")
            segment_id = _nested_id(feature_segment and feature_segment.get("segment"))
            if segment_id is None:
                continue
            overrides[segment_id] = StateRef(
                id=state["id"],
                path=f"/features/featurestates/{state['id']}/",
                enabled=bool(state["enabled"]),
                segment_id=segment_id,
            )
        return overrides

    def set_enabled(self, ref: StateRef, enabled: bool) -> None:
        response = self._http.patch(ref.path, json={"enabled": enabled})
        self._check(response, f"Setting {ref.label} to {enabled}")
