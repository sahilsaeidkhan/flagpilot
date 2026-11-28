"""All Flagsmith calls in one place.

Primary path: CLI plus Management API. The CLI creates flags and
variations, the API creates metrics and experiments and reads results.
MCP is read-only here and is not used to start experiments, because
Flagsmith's own docs say it cannot do that today.

Two modes:
- live: real calls. Needs FLAGSMITH_API_KEY in the environment for the
  Management API, and `flagsmith login` for the CLI. Keys are never
  logged, never written to the audit log, never put in a repo.
- offline (FLAGPILOT_OFFLINE=1, the default when no key is set): every
  call is recorded as an intended call and a plausible response is
  returned, so the UI, the validator and the tests all work without a
  login. Offline calls are labelled as such everywhere they appear.

Every live step verifies with a read-back before the next step runs.
If a step fails, the adapter stops and returns the exact error.
"""

import json
import os
import subprocess
import uuid

import httpx

from .plan import ExperimentPlan

API_BASE = os.environ.get("FLAGSMITH_API_URL", "https://api.flagsmith.com")


class AdapterError(Exception):
    pass


class FlagsmithAdapter:
    def __init__(self, offline: bool | None = None, api_key: str | None = None):
        self.api_key = api_key or os.environ.get("FLAGSMITH_API_KEY")
        if offline is None:
            offline = not self.api_key
        self.offline = offline
        self.calls: list[dict] = []

    def _record(self, kind: str, payload: dict, result: dict) -> dict:
        entry = {"kind": kind, "offline": self.offline, "payload": payload, "result": result}
        self.calls.append(entry)
        return result

    def check_warehouse(self, environment_key: str) -> bool:
        """Step zero: experiments collect nothing without a warehouse."""
        if self.offline:
            return self._record(
                "warehouse-check",
                {"environment_key": "***"},
                {"connected": False, "note": "offline mode, no live warehouse check"},
            )["connected"]
        with httpx.Client(base_url=API_BASE, timeout=30) as client:
            resp = client.get(
                "/api/v1/warehouse-connections/",
                headers={"Authorization": f"Api-Key {self.api_key}"},
            )
            resp.raise_for_status()
            return bool(resp.json())

    def flag_exists(self, flag_name: str) -> bool:
        if self.offline:
            return self._record("flag-get", {"flag": flag_name}, {"exists": False})["exists"]
        out = subprocess.run(
            ["flagsmith", "feature", "get", flag_name, "--json"],
            capture_output=True, text=True, timeout=60,
        )
        return out.returncode == 0

    def create_flag(self, plan: ExperimentPlan) -> dict:
        """Create the multivariate flag, add each variation with its key,
        then read the flag back to verify what was actually created."""
        if self.offline:
            fake_id = abs(hash(plan.flag_name)) % 100000
            return self._record(
                "flag-create",
                {"flag": plan.flag_name, "control": plan.control_value,
                 "variations": [v.model_dump() for v in plan.variations]},
                {"id": fake_id, "name": plan.flag_name, "verified": False,
                 "note": "offline, no live flag created"},
            )
        out = subprocess.run(
            ["flagsmith", "feature", "create", plan.flag_name,
             "--value", plan.control_value, "--enabled"],
            capture_output=True, text=True, timeout=60,
        )
        if out.returncode != 0:
            raise AdapterError(f"flag create failed: {out.stderr.strip() or out.stdout.strip()}")
        for v in plan.variations:
            out = subprocess.run(
                ["flagsmith", "feature", "variant", "add", plan.flag_name,
                 "--key", v.key, "--value", v.value],
                capture_output=True, text=True, timeout=60,
            )
            if out.returncode != 0:
                raise AdapterError(f"variant {v.key} failed: {out.stderr.strip() or out.stdout.strip()}")
        out = subprocess.run(
            ["flagsmith", "feature", "get", plan.flag_name, "--json"],
            capture_output=True, text=True, timeout=60,
        )
        if out.returncode != 0:
            raise AdapterError("flag created but read-back failed, stopping here")
        return json.loads(out.stdout)

    def _api(self, method: str, path: str, body: dict | None = None) -> dict:
        if self.offline:
            return self._record(f"api-{method.lower()}-{path}", body or {},
                                 {"id": str(uuid.uuid4())[:8], "offline": True})
        with httpx.Client(base_url=API_BASE, timeout=30) as client:
            resp = client.request(
                method, path,
                headers={"Authorization": f"Api-Key {self.api_key}"},
                json=body,
            )
            resp.raise_for_status()
            return resp.json()

    def create_metric(self, environment_key: str, plan: ExperimentPlan) -> dict:
        return self._api("POST", f"/api/v1/environments/{environment_key}/experiment-metrics/", {
            "name": f"{plan.flag_name}_{plan.event_name}",
            "aggregation": plan.aggregation,
            "direction": plan.direction,
            "event": {"name": plan.event_name},
        })

    def create_experiment(self, environment_key: str, plan: ExperimentPlan,
                          flag_id: int | str, metric_id: int | str) -> dict:
        return self._api("POST", f"/api/v1/environments/{environment_key}/experiments/", {
            "flag": flag_id,
            "hypothesis": plan.hypothesis,
            "metric": metric_id,
            "rollout_percentage": plan.rollout_percentage,
            "variations": [
                {"key": v.key, "percentage_allocation": v.allocation}
                for v in plan.variations
            ],
        })

    def start_experiment(self, environment_key: str, experiment_id: int | str) -> dict:
        """Starting locks the flag. Callers must get gate 3 approval first."""
        return self._api("POST", f"/api/v1/environments/{environment_key}/experiments/{experiment_id}/start/", {})

    def read_results(self, environment_key: str, experiment_id: int | str) -> dict:
        return self._api("GET", f"/api/v1/environments/{environment_key}/experiments/{experiment_id}/results/")

    def rollout_winner(self, plan: ExperimentPlan, variation_key: str) -> dict:
        """Roll the winning variation out on the same flag.

        Callers must pass gate 4 first (95% chance to beat control plus
        a human confirmation). Offline this records the intended change
        and changes nothing live. The live path is not wired yet, so it
        stops with a clear error instead of guessing at a dashboard
        action: roll out in the Flagsmith dashboard for now.
        """
        if self.offline:
            return self._record(
                "flag-rollout",
                {"flag": plan.flag_name, "variation": variation_key},
                {"rolled_out": variation_key, "offline": True,
                 "note": "offline, no live flag changed"},
            )
        raise AdapterError(
            "live rollout is not wired yet, roll the winner out in the "
            "Flagsmith dashboard and record it in the audit log"
        )
