"""Full HTTP flow through the FastAPI service, in-process.

Covers the Day-1 spine end to end: prompt -> validated plan ->
gate 1 approval -> offline creation in Flagsmith -> audit log.
Runs in offline mode (no key set), so nothing live is created.
"""

import os

os.environ["FLAGPILOT_DB"] = "/tmp/flagpilot-api-test.db"
# Fresh database for this test module. It has to go before the service
# is imported, because the service opens its store at import time and
# deleting the file under an open connection breaks later writes.
if os.path.exists("/tmp/flagpilot-api-test.db"):
    os.remove("/tmp/flagpilot-api-test.db")

from fastapi.testclient import TestClient  # noqa: E402

from src.flagpilot.service import app  # noqa: E402

PROMPT = (
    'Test the signup button. Version A says "Get started", '
    'version B says "Create free account". '
    "Success is a completed signup. Put 20% of traffic in the test."
)

client = TestClient(app)


def test_full_flow_offline():
    run = client.post("/runs", json={"prompt": PROMPT})
    assert run.status_code == 200, run.text
    body = run.json()
    assert body["status"] == "planned"
    assert body["plan"]["flag_name"] == "signup_button"
    assert body["plan"]["event_name"] == "signup_completed"
    rid = body["id"]

    # Create before approval must be refused.
    assert client.post(f"/runs/{rid}/create").status_code == 409

    approved = client.post(f"/runs/{rid}/approve-plan")
    assert approved.status_code == 200
    assert approved.json()["status"] == "plan_approved"

    created = client.post(f"/runs/{rid}/create")
    assert created.status_code == 200, created.text
    assert created.json()["offline"] is True
    assert created.json()["flag"]["name"] == "signup_button"
    assert "signup_completed" in created.json()["code_snippet"]

    got = client.get(f"/runs/{rid}")
    assert got.json()["status"] == "created"
    kinds = [a["kind"] for a in got.json()["audit"]]
    assert kinds == ["plan_created", "gate_1_approved", "created_in_flagsmith"]


def test_prompt_missing_success_asks_a_question():
    resp = client.post("/runs", json={"prompt": "Test the signup button."})
    assert resp.status_code == 422
    assert "question" in resp.json()["detail"]
