"""Gate 3 (start) and gate 4 (rollout) through the HTTP service.

Offline mode throughout. Covers: start refused without an explicit
confirmation, start allowed with one, simulated traffic, the results
view, rollout refused below the 95% line with the reason written to
the audit log, and rollout allowed at or past it.
"""

import os
import sys

# Use this module's own database only when the service is not already
# imported (the full suite imports it in test_api.py with its own db).
if "src.flagpilot.service" not in sys.modules:
    os.environ["FLAGPILOT_DB"] = "/tmp/flagpilot-gates-test.db"
    if os.path.exists("/tmp/flagpilot-gates-test.db"):
        os.remove("/tmp/flagpilot-gates-test.db")

from fastapi.testclient import TestClient  # noqa: E402

from src.flagpilot.gates import rollout_refusal, start_refusal  # noqa: E402
from src.flagpilot.service import app  # noqa: E402

PROMPT = (
    'Test the signup button. Version A says "Get started", '
    'version B says "Create free account". '
    "Success is a completed signup. Put 20% of traffic in the test."
)

client = TestClient(app)


def test_gate_checks_in_plain_code():
    assert "locks the flag" in start_refusal(False)
    assert start_refusal(True) is None
    assert "95%" in rollout_refusal(0.60, True)
    assert "no results" in rollout_refusal(None, True)
    assert "explicit confirmation" in rollout_refusal(0.97, False)
    assert rollout_refusal(0.95, True) is None
    assert rollout_refusal(0.97, True) is None


def _running_run() -> str:
    run = client.post("/runs", json={"prompt": PROMPT})
    assert run.status_code == 200, run.text
    rid = run.json()["id"]
    assert client.post(f"/runs/{rid}/approve-plan").status_code == 200
    assert client.post(f"/runs/{rid}/create").status_code == 200
    return rid


def test_start_gate_refuses_without_confirmation_then_allows():
    rid = _running_run()
    refused = client.post(f"/runs/{rid}/start", json={"confirm": False})
    assert refused.status_code == 409
    assert "locks the flag" in refused.json()["detail"]
    assert client.get(f"/runs/{rid}").json()["status"] == "created"

    started = client.post(f"/runs/{rid}/start", json={"confirm": True})
    assert started.status_code == 200, started.text
    assert started.json()["status"] == "running"

    kinds = [a["kind"] for a in client.get(f"/runs/{rid}").json()["audit"]]
    assert "gate_3_refused" in kinds
    assert "gate_3_approved" in kinds
    assert "experiment_started" in kinds


def test_rollout_gate_refuses_below_95_then_allows_past_it():
    rid = _running_run()
    assert client.post(f"/runs/{rid}/start", json={"confirm": True}).status_code == 200

    # No gap between versions: chance to beat control stays under 95%.
    flat = client.post(f"/runs/{rid}/simulate", json={
        "users": 600, "control_rate": 0.12, "variation_rate": 0.12, "seed": 7})
    assert flat.status_code == 200, flat.text
    assert flat.json()["results"]["simulated"] is True

    refused = client.post(f"/runs/{rid}/rollout", json={"confirm": True})
    assert refused.status_code == 409
    assert "below the 95% line" in refused.json()["detail"]
    assert client.get(f"/runs/{rid}").json()["status"] == "running"

    # A clear gap: the variation earns its rollout.
    won = client.post(f"/runs/{rid}/simulate", json={
        "users": 600, "control_rate": 0.10, "variation_rate": 0.18, "seed": 7})
    assert won.status_code == 200
    results = client.get(f"/runs/{rid}/results")
    assert results.status_code == 200
    assert "simulated" in results.json()["summary"]

    rolled = client.post(f"/runs/{rid}/rollout", json={"confirm": True})
    assert rolled.status_code == 200, rolled.text
    assert rolled.json()["status"] == "rolled_out"
    assert rolled.json()["chance_to_beat_control"] >= 0.95

    kinds = [a["kind"] for a in client.get(f"/runs/{rid}").json()["audit"]]
    assert "traffic_simulated" in kinds
    assert "gate_4_refused" in kinds
    assert "gate_4_approved" in kinds
    assert "rolled_out" in kinds


def test_results_before_simulation_is_a_clear_404():
    rid = _running_run()
    assert client.post(f"/runs/{rid}/start", json={"confirm": True}).status_code == 200
    resp = client.get(f"/runs/{rid}/results")
    assert resp.status_code == 404
    assert "no results yet" in resp.json()["detail"]
