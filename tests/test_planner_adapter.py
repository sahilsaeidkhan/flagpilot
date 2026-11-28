import pytest

from src.flagpilot.adapter import FlagsmithAdapter
from src.flagpilot.codegen import python_snippet, reporter_summary
from src.flagpilot.planner import MissingInfo, plan_from_prompt
from src.flagpilot.validator import validate_plan

PROMPT = (
    'Test the signup button. Version A says "Get started", '
    'version B says "Create free account". '
    "Success is a completed signup. Put 20% of traffic in the test."
)


def test_example_prompt_parses_and_validates():
    plan = plan_from_prompt(PROMPT)
    assert plan.control_value == "Get started"
    assert plan.variations[0].value == "Create free account"
    assert plan.event_name == "signup_completed"
    assert plan.rollout_percentage == 20
    assert plan.control_allocation + sum(v.allocation for v in plan.variations) == 100
    assert validate_plan(plan) == []


def test_prompt_missing_versions_asks_a_question():
    with pytest.raises(MissingInfo) as exc:
        plan_from_prompt("Test the signup button. Success is a completed signup.")
    assert "versions" in exc.value.question


def test_prompt_missing_success_asks_a_question():
    with pytest.raises(MissingInfo):
        plan_from_prompt('Test the signup button. Version A says "Get started".')


def test_offline_adapter_records_calls_and_creates_nothing_live():
    plan = plan_from_prompt(PROMPT)
    adapter = FlagsmithAdapter(offline=True)
    assert adapter.flag_exists(plan.flag_name) is False
    flag = adapter.create_flag(plan)
    assert flag["name"] == plan.flag_name
    assert flag["note"].startswith("offline")
    assert adapter.calls[0]["offline"] is True


def test_code_snippet_uses_exact_event_name():
    plan = plan_from_prompt(PROMPT)
    snippet = python_snippet(plan)
    assert 'track_event("signup_completed")' in snippet
    assert f'get_experiment_flag("{plan.flag_name}")' in snippet
    assert "flush()" in snippet


def test_reporter_recommends_rollout_only_past_95():
    assert "Roll out" in reporter_summary(
        {"variations": [{"key": "v1", "win_probability": 0.97, "lift": 12}]})
    assert "Wait" in reporter_summary(
        {"variations": [{"key": "v1", "win_probability": 0.60, "lift": 3}]})
    assert "No results" in reporter_summary({"variations": []})
