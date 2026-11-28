"""Sample signup app and traffic simulator, offline.

The simulator is simulated traffic and is labelled as such in every
result it returns. These tests check the labelling as well as the
numbers, because presenting simulated results as real ones is the one
mistake this project must not make.
"""

from src.flagpilot import simulator
from src.flagpilot.planner import plan_from_prompt
from src.flagpilot.sampleapp import SampleSignupApp

PROMPT = (
    'Test the signup button. Version A says "Get started", '
    'version B says "Create free account". '
    "Success is a completed signup. Put 20% of traffic in the test."
)


def test_sample_app_serves_both_variations_and_records_events():
    plan = plan_from_prompt(PROMPT)
    app = SampleSignupApp(plan)
    seen = set()
    for i in range(200):
        page = app.serve(f"user-{i}")
        seen.add(page["variation_key"])
        assert page["headline"] == page["button_text"]
        assert page["event_name"] == "signup_completed"
    assert seen == {"control", "variant_1"}
    assert len(app.log.exposures()) == 200

    event = app.signup("user-0")
    assert event["kind"] == "conversion"
    assert event["event_name"] == "signup_completed"
    assert event["simulated"] is False


def test_sample_app_assignment_is_stable_per_user():
    plan = plan_from_prompt(PROMPT)
    app = SampleSignupApp(plan)
    assert app.assign("user-42") == app.assign("user-42")


def test_simulator_labels_traffic_and_records_both_variations():
    plan = plan_from_prompt(PROMPT)
    results = simulator.simulate(plan, users=600, seed=7)
    assert results["simulated"] is True
    assert "simulated" in results["label"]
    assert results["event_name"] == "signup_completed"
    assert results["control"]["exposures"] > 0
    assert results["variations"][0]["exposures"] > 0
    total_conversions = results["control"]["conversions"] + \
        results["variations"][0]["conversions"]
    assert total_conversions > 0
    assert all(e["simulated"] for e in results["events"])


def test_simulator_clear_gap_gives_a_high_chance_to_beat_control():
    plan = plan_from_prompt(PROMPT)
    results = simulator.simulate(
        plan, users=600, control_rate=0.10, variation_rate=0.18, seed=7)
    chance = results["variations"][0]["chance_to_beat_control"]
    assert chance >= 0.95
    summary = simulator.plain_english(results)
    assert "simulated" in summary
    assert "95% line" in summary


def test_simulator_no_gap_stays_below_the_rollout_line():
    plan = plan_from_prompt(PROMPT)
    results = simulator.simulate(
        plan, users=600, control_rate=0.12, variation_rate=0.12, seed=7)
    chance = results["variations"][0]["chance_to_beat_control"]
    assert chance < 0.95
    assert "do not roll out" in simulator.plain_english(results)
