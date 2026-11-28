"""Streamlit UI: one screen per step, no hidden state.

Prompt -> plan card -> approve (gate 1) -> create in Flagsmith ->
code snippet -> sample app preview -> traffic simulator (simulated,
labelled) -> results view -> start (gate 3) -> rollout (gate 4).
Starting and rollout are separate steps with their own explicit
confirmations. Gate decisions taken here are written to the same
SQLite audit log the service uses.
"""

import os
import uuid
from datetime import datetime, timezone

import streamlit as st

from src.flagpilot import simulator
from src.flagpilot.gates import rollout_refusal, start_refusal
from src.flagpilot.plan import ExperimentPlan
from src.flagpilot.planner import MissingInfo, plan_from_prompt
from src.flagpilot.store import Store
from src.flagpilot.validator import validate_plan

st.set_page_config(page_title="FlagPilot", page_icon="🚩")
st.title("FlagPilot")
st.write("Describe the test in plain English. FlagPilot turns it into a "
         "checked plan. Nothing is created in Flagsmith until you approve it.")
st.caption("Offline mode is on when no Flagsmith key is set. "
           "Offline runs create nothing live and are labelled as such.")

prompt = st.text_area(
    "What do you want to test?",
    value='Test the signup button. Version A says "Get started", '
          'version B says "Create free account". '
          "Success is a completed signup. Put 20% of traffic in the test.",
    height=120,
)

if st.button("Make a plan"):
    try:
        plan = plan_from_prompt(prompt)
    except MissingInfo as exc:
        st.warning(exc.question)
        st.stop()
    problems = validate_plan(plan)
    if problems:
        st.error("This plan does not pass the checks:")
        for p in problems:
            st.write(f"- {p}")
        st.stop()
    st.session_state["plan"] = plan.model_dump()
    st.success("Plan passes all checks. Review it below before anything is created.")

plan = st.session_state.get("plan")
if plan:
    st.subheader("Plan")
    st.write(f"**Flag:** `{plan['flag_name']}` in {plan['environment']}")
    st.write(f"**Control:** {plan['control_value']}")
    for v in plan["variations"]:
        st.write(f"**{v['key']}:** {v['value']} — {v['allocation']}% "
                 f"(control gets {100 - sum(x['allocation'] for x in plan['variations']):.1f}%)")
    st.write(f"**Success event:** `{plan['event_name']}` "
             f"({plan['aggregation']}, direction {plan['direction']})")
    st.write(f"**Rollout:** {plan['rollout_percentage']}% of traffic")
    st.write(f"**Hypothesis:** {plan['hypothesis']}")
    st.info("Gate 1: approving this plan is the only way anything gets "
            "created in Flagsmith. The API step lives in the FastAPI service "
            "(`/runs` then `/approve-plan` then `/create`).")
    st.caption(f"Keys come from environment variables only. "
               f"Offline mode: {'on' if not os.environ.get('FLAGSMITH_API_KEY') else 'off'}.")

    plan_obj = ExperimentPlan.model_validate(plan)

    def audit(kind: str, detail: dict) -> None:
        """Write a gate decision to the shared SQLite audit log."""
        store = Store(os.environ.get("FLAGPILOT_DB", "flagpilot.db"))
        if "ui_run_id" not in st.session_state:
            run_id = uuid.uuid4().hex[:12]
            store.create_run(run_id, prompt, datetime.now(timezone.utc).isoformat())
            store.save_plan(run_id, plan_obj.model_dump_json())
            st.session_state["ui_run_id"] = run_id
        store.log(st.session_state["ui_run_id"], kind, detail,
                  datetime.now(timezone.utc).isoformat())

    st.subheader("Sample signup app")
    st.write("This is the page the experiment runs on. The tested text is "
             "the headline and the signup button. A signup records the "
             f"`{plan['event_name']}` event, the exact name the metric counts.")
    st.write(f"**control:** headline and button both say "
             f"\"{plan['control_value']}\"")
    for v in plan["variations"]:
        st.write(f"**{v['key']}:** headline and button both say "
                 f"\"{v['value']}\"")

    st.subheader("Traffic simulator")
    st.warning("Simulated traffic only. These are fake users sent through "
               "the sample app so results can be shown in minutes. This is "
               "not real visitor data and proves the pipeline, not a product "
               "decision.")
    users = st.number_input("Simulated users", min_value=50, max_value=5000,
                            value=600, step=50)
    if st.button("Run simulated traffic"):
        st.session_state["results"] = simulator.simulate(plan_obj, users=int(users))
    results = st.session_state.get("results")
    if results:
        st.subheader("Results (simulated, offline)")
        control = results["control"]
        st.write(f"**Control:** {control['conversions']} signups from "
                 f"{control['exposures']} views ({control['rate']:.1%})")
        for v in results["variations"]:
            st.write(f"**{v['key']}** (\"{v['value']}\"): {v['conversions']} "
                     f"signups from {v['exposures']} views ({v['rate']:.1%}), "
                     f"lift {v['lift']:+.1f}%, chance to beat control "
                     f"{v['chance_to_beat_control']:.0%}")
        st.write(simulator.plain_english(results))

    st.subheader("Gate 3: start the experiment")
    st.write("Starting locks the flag. It cannot be edited while the test "
             "runs, so this step needs its own explicit confirmation.")
    start_ok = st.checkbox("I understand starting locks the flag", key="gate3")
    if st.button("Start experiment"):
        reason = start_refusal(start_ok)
        if reason:
            audit("gate_3_refused", {"gate": "start", "reason": reason})
            st.error(reason)
        else:
            audit("gate_3_approved", {"gate": "start", "flag": plan["flag_name"]})
            st.session_state["started"] = True
            st.success("Gate 3 approved and written to the audit log. In the "
                       "service this is `POST /runs/{id}/start`, which calls "
                       "Flagsmith to start the experiment.")

    st.subheader("Gate 4: roll out the winner")
    st.write("A winner rolls out only at or past a 95% chance to beat "
             "control, and only with a human confirmation.")
    rollout_ok = st.checkbox("I confirm rolling out the winner", key="gate4")
    if st.button("Roll out winner"):
        best = simulator.best_variation(results) if results else None
        chance = best["chance_to_beat_control"] if best else None
        reason = rollout_refusal(chance, rollout_ok)
        if reason:
            audit("gate_4_refused", {"gate": "rollout", "reason": reason,
                                     "chance_to_beat_control": chance})
            st.error(reason)
        else:
            audit("gate_4_approved", {"gate": "rollout", "variation": best["key"],
                                      "chance_to_beat_control": chance})
            st.success(f"Gate 4 approved: '{best['key']}' rolls out at a "
                       f"{chance:.0%} chance to beat control. Written to "
                       "the audit log.")
