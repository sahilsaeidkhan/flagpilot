"""FastAPI service. Holds run state, exposes the steps as endpoints.

Flow: POST /runs (prompt -> plan, validated) -> POST /runs/{id}/approve-plan
(gate 1) -> POST /runs/{id}/create (flag, metric, experiment via the
adapter) -> POST /runs/{id}/start (gate 3, explicit confirmation, starting
locks the flag) -> POST /runs/{id}/simulate (simulated traffic, labelled)
-> GET /runs/{id}/results (plain-English results view) ->
POST /runs/{id}/rollout (gate 4, only at or past 95% chance to beat
control) -> GET /runs/{id} (status plus audit log).

The UI stays thin and the logic stays testable. Starting an experiment
and rolling out a winner are separate endpoints, behind their own
approvals, and are not wired to run automatically. Every gate decision,
allowed or refused, is written to the audit log.
"""

import json
import os
import uuid
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from . import simulator
from .adapter import AdapterError, FlagsmithAdapter
from .codegen import python_snippet
from .gates import rollout_refusal, start_refusal
from .plan import ExperimentPlan
from .planner import MissingInfo, plan_from_prompt
from .store import Store
from .validator import validate_plan

app = FastAPI(title="FlagPilot", version="0.1.0")
store = Store(os.environ.get("FLAGPILOT_DB", "flagpilot.db"))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class PromptIn(BaseModel):
    prompt: str


class PlanIn(BaseModel):
    plan: ExperimentPlan


class ConfirmIn(BaseModel):
    confirm: bool = False


class SimulateIn(BaseModel):
    users: int = 600
    control_rate: float = 0.10
    variation_rate: float = 0.18
    seed: int = 7


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "offline": not bool(os.environ.get("FLAGSMITH_API_KEY"))}


@app.post("/runs")
def create_run(body: PromptIn) -> dict:
    try:
        plan = plan_from_prompt(body.prompt)
    except MissingInfo as exc:
        raise HTTPException(status_code=422, detail={"question": exc.question})
    problems = validate_plan(plan)
    if problems:
        raise HTTPException(status_code=422, detail={"problems": problems})
    run_id = uuid.uuid4().hex[:12]
    store.create_run(run_id, body.prompt, _now())
    store.save_plan(run_id, plan.model_dump_json())
    store.log(run_id, "plan_created", {"flag": plan.flag_name}, _now())
    return {"id": run_id, "plan": plan.model_dump(), "status": "planned"}


@app.get("/runs/{run_id}")
def get_run(run_id: str) -> dict:
    run = store.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="run not found")
    run["audit"] = store.audit_for(run_id)
    return run


@app.post("/runs/{run_id}/approve-plan")
def approve_plan(run_id: str) -> dict:
    run = store.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="run not found")
    if run["status"] != "planned":
        raise HTTPException(status_code=409, detail=f"run is {run['status']}, plan approval is closed")
    store.set_status(run_id, "plan_approved")
    store.log(run_id, "gate_1_approved", {"gate": "plan"}, _now())
    return {"id": run_id, "status": "plan_approved"}


@app.post("/runs/{run_id}/create")
def create_in_flagsmith(run_id: str) -> dict:
    """Gate 1 must be approved first. Creates flag, metric, experiment."""
    run = store.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="run not found")
    if run["status"] != "plan_approved":
        raise HTTPException(status_code=409, detail="approve the plan first (gate 1)")
    plan = ExperimentPlan.model_validate(run["plan"])
    adapter = FlagsmithAdapter()
    env_key = os.environ.get("FLAGSMITH_ENVIRONMENT_KEY", "development")
    try:
        if adapter.flag_exists(plan.flag_name):
            raise HTTPException(status_code=409, detail=f"flag '{plan.flag_name}' already exists")
        flag = adapter.create_flag(plan)
        metric = adapter.create_metric(env_key, plan)
        experiment = adapter.create_experiment(env_key, plan, flag.get("id"), metric.get("id"))
    except AdapterError as exc:
        store.log(run_id, "create_failed", {"error": str(exc)}, _now())
        raise HTTPException(status_code=502, detail=str(exc))
    store.set_status(run_id, "created")
    store.set_meta(run_id, "experiment_id", str(experiment.get("id")))
    store.log(run_id, "created_in_flagsmith",
               {"flag": plan.flag_name, "offline": adapter.offline, "calls": adapter.calls}, _now())
    return {
        "id": run_id, "status": "created", "offline": adapter.offline,
        "flag": flag, "metric": metric, "experiment": experiment,
        "code_snippet": python_snippet(plan),
    }


def _get_run_or_404(run_id: str) -> dict:
    run = store.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="run not found")
    return run


@app.post("/runs/{run_id}/start")
def start_experiment(run_id: str, body: ConfirmIn) -> dict:
    """Gate 3: explicit confirmation, because starting locks the flag."""
    run = _get_run_or_404(run_id)
    if run["status"] != "created":
        raise HTTPException(status_code=409, detail=f"run is {run['status']}, it must be created before it can start")
    reason = start_refusal(body.confirm)
    if reason:
        store.log(run_id, "gate_3_refused", {"gate": "start", "reason": reason}, _now())
        raise HTTPException(status_code=409, detail=reason)
    plan = ExperimentPlan.model_validate(run["plan"])
    adapter = FlagsmithAdapter()
    env_key = os.environ.get("FLAGSMITH_ENVIRONMENT_KEY", "development")
    experiment_id = store.get_meta(run_id, "experiment_id") or "unknown"
    try:
        started = adapter.start_experiment(env_key, experiment_id)
    except AdapterError as exc:
        store.log(run_id, "start_failed", {"error": str(exc)}, _now())
        raise HTTPException(status_code=502, detail=str(exc))
    store.set_status(run_id, "running")
    store.log(run_id, "gate_3_approved", {"gate": "start", "flag": plan.flag_name}, _now())
    store.log(run_id, "experiment_started",
              {"experiment_id": experiment_id, "offline": adapter.offline}, _now())
    return {"id": run_id, "status": "running", "offline": adapter.offline, "started": started}


@app.post("/runs/{run_id}/simulate")
def simulate_traffic(run_id: str, body: SimulateIn) -> dict:
    """Run simulated traffic through the sample app. Labelled, always."""
    run = _get_run_or_404(run_id)
    if run["status"] != "running":
        raise HTTPException(status_code=409, detail=f"run is {run['status']}, start the experiment (gate 3) before sending traffic")
    plan = ExperimentPlan.model_validate(run["plan"])
    results = simulator.simulate(
        plan, users=body.users, control_rate=body.control_rate,
        variation_rate=body.variation_rate, seed=body.seed,
    )
    stored = {k: v for k, v in results.items() if k != "events"}
    store.set_meta(run_id, "results", json.dumps(stored))
    groups = [results["control"]] + results["variations"]
    store.log(run_id, "traffic_simulated",
              {"simulated": True, "users": results["users"],
               "exposures": sum(g["exposures"] for g in groups),
               "conversions": sum(g["conversions"] for g in groups)},
              _now())
    return {"id": run_id, "results": stored, "summary": simulator.plain_english(results)}


@app.get("/runs/{run_id}/results")
def get_results(run_id: str) -> dict:
    """The results view: numbers plus a plain-English summary."""
    _get_run_or_404(run_id)
    raw = store.get_meta(run_id, "results")
    if not raw:
        raise HTTPException(status_code=404, detail="no results yet, run the traffic simulator or wait for live results")
    results = json.loads(raw)
    return {"id": run_id, "results": results, "summary": simulator.plain_english(results)}


@app.post("/runs/{run_id}/rollout")
def rollout_winner(run_id: str, body: ConfirmIn) -> dict:
    """Gate 4: roll out only at or past 95% chance to beat control."""
    run = _get_run_or_404(run_id)
    if run["status"] != "running":
        raise HTTPException(status_code=409, detail=f"run is {run['status']}, only a running experiment can roll out a winner")
    raw = store.get_meta(run_id, "results")
    results = json.loads(raw) if raw else None
    best = simulator.best_variation(results) if results else None
    chance = best["chance_to_beat_control"] if best else None
    reason = rollout_refusal(chance, body.confirm)
    if reason:
        store.log(run_id, "gate_4_refused",
                  {"gate": "rollout", "reason": reason, "chance_to_beat_control": chance}, _now())
        raise HTTPException(status_code=409, detail=reason)
    plan = ExperimentPlan.model_validate(run["plan"])
    adapter = FlagsmithAdapter()
    try:
        outcome = adapter.rollout_winner(plan, best["key"])
    except AdapterError as exc:
        store.log(run_id, "rollout_failed", {"error": str(exc)}, _now())
        raise HTTPException(status_code=502, detail=str(exc))
    store.set_status(run_id, "rolled_out")
    store.log(run_id, "gate_4_approved",
              {"gate": "rollout", "variation": best["key"], "chance_to_beat_control": chance}, _now())
    store.log(run_id, "rolled_out",
              {"variation": best["key"], "offline": adapter.offline, "outcome": outcome}, _now())
    return {"id": run_id, "status": "rolled_out", "variation": best["key"],
            "chance_to_beat_control": chance, "offline": adapter.offline}
