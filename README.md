# FlagPilot

An AI agent that runs a Flagsmith experiment lifecycle. You describe the
test in plain English. FlagPilot turns it into a checked plan, shows you
the plan, and only after you approve it creates the flag, the metric and
the experiment, generates the integration code, and reports the results.

The rule it follows: the agent proposes, a human decides, at every step
that changes anything. Four gates: plan, code, start, rollout.

Track 02, AI Agents and Feature Flags, Toggle Wars (Flagsmith) Hackathon,
WeMakeDevs. Hacking 26-29 Nov 2026.

## Status, Day 3 (28 Nov)

Day 1 (26 Nov) built the spine: FastAPI service, plan schema,
plain-code validator, rule-based planner, Flagsmith adapter (CLI for
flags, Management API for metrics and experiments), Python code
generator, Streamlit plan screen, SQLite audit log.

Day 2 and 3 added the rest of the lifecycle, all working in offline
mode: the sample signup app, the traffic simulator, gates 3 and 4 in
both the service and the Streamlit UI, and a results view that
explains the numbers in plain English. 24 tests pass now, including
the full HTTP flow (prompt -> plan -> gate 1 approval -> offline
creation -> gate 3 start -> simulated traffic -> results -> gate 4
rollout) and the refusal paths: gate 3 without an explicit
confirmation, and gate 4 below the 95% line, with the refusal and its
reason written to the audit log.

What is still not done, plainly: metric and experiment creation
against live Flagsmith is NOT done. It needs a live login and a
connected warehouse on the environment, and neither was available in
the offline work. Live rollout is also not wired yet; the adapter
stops with a clear error and the winner is rolled out in the
Flagsmith dashboard for now. Everything else in this repo runs and is
tested without a login, with offline calls labelled as offline.

## How a run flows

1. Prompt in, in the Streamlit page or `POST /runs`.
2. The planner extracts a structured plan. If the prompt is missing
   what to test, what counts as success, or which environment to use,
   it asks, in that order.
3. The validator checks the plan with plain code: every variation has
   a key, allocations leave room for control, the event name is one
   consistent string, the hypothesis is written down.
4. Gate 1: a human approves the plan. Nothing has been written to
   Flagsmith yet.
5. On approval, the adapter creates the multivariate flag through the
   CLI, adds each variation with its key, reads the flag back to
   verify it, then creates the metric and the experiment through the
   API. A failed step stops the run and shows the exact error.
6. The code generator produces the SDK snippet. Gate 2 approves the
   diff before any file is written.
7. Gate 3 starts the experiment (`POST /runs/{id}/start`). Starting
   locks the flag, so it needs an explicit confirmation, not a plain
   click. A refusal is written to the audit log with its reason.
8. Traffic runs through the sample signup app. The app serves the
   tested text as the headline and the signup button, bucketed by
   user id, and a signup records the plan's event name (for the
   example, `signup_completed`). The traffic simulator sends labelled
   simulated users through both versions so results can be shown in
   minutes. Simulated means simulated, in the code, the UI and here.
9. The results view (`GET /runs/{id}/results`) shows each version's
   views, signups, conversion rate, lift and chance to beat control,
   plus a plain-English verdict: roll out, wait, or inconclusive.
10. Gate 4 rolls out the winner (`POST /runs/{id}/rollout`), only
    when the best variation is at or past a 95% chance to beat
    control and a human confirms. Below the line it refuses, says
    why with the actual number, and logs the refusal.

## Run it

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# API (offline mode when no key is set, nothing live is created)
uvicorn src.flagpilot.service:app --reload

# UI
streamlit run ui.py

# Tests
pytest -q
```

## Configuration

All secrets come from environment variables, never from the UI, the
audit log, or the repo:

- `FLAGSMITH_API_KEY` — Organisation API token for the Management API.
- `FLAGSMITH_ENVIRONMENT_KEY` — environment key for the SDK.
- `FLAGPILOT_MODEL_KEY` — optional, model key for the LLM planner.
  Without it, the rule-based parser and the form are used instead.
- `FLAGPILOT_OFFLINE=1` — force offline mode. Every call is recorded
  as an intended call and labelled offline, so the UI and tests work
  without a login.

## Honest limitations

- FlagPilot does not start experiments through MCP, because
  Flagsmith's MCP server cannot start experiments today. It uses the
  CLI and API for that, and MCP only for reads.
- Simulated traffic proves the pipeline works. It does not prove a
  real product decision.
- The code generator covers Python first. Anything else gets the plan
  and the Flagsmith objects, but the code step is manual.
- Experimentation itself is a Flagsmith beta feature. Behaviour and
  endpoints may shift.
