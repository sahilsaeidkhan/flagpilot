from src.flagpilot.plan import ExperimentPlan, Variation
from src.flagpilot.validator import validate_plan


def good_plan(**overrides):
    data = {
        "flag_name": "signup_button",
        "control_value": "Get started",
        "variations": [Variation(key="variant_1", value="Create free account", allocation=50)],
        "event_name": "signup_completed",
        "hypothesis": "A clearer label increases signups.",
    }
    data.update(overrides)
    return ExperimentPlan(**data)


def test_good_plan_passes():
    assert validate_plan(good_plan()) == []


def test_variation_without_key_fails():
    plan = good_plan(variations=[Variation(key="", value="Create free account", allocation=50)])
    problems = validate_plan(plan)
    assert any("no key" in p for p in problems)


def test_allocations_leaving_no_control_fail():
    plan = good_plan(variations=[
        Variation(key="v1", value="A", allocation=60),
        Variation(key="v2", value="B", allocation=50),
    ])
    assert any("control would get" in p for p in validate_plan(plan))


def test_duplicate_keys_fail():
    plan = good_plan(variations=[
        Variation(key="v1", value="A", allocation=40),
        Variation(key="v1", value="B", allocation=40),
    ])
    assert any("unique" in p for p in validate_plan(plan))


def test_event_name_with_capitals_fails():
    assert any("event name" in p for p in validate_plan(good_plan(event_name="Signup_Completed")))


def test_reserved_control_flag_name_fails():
    assert validate_plan(good_plan(flag_name="control"))


def test_empty_hypothesis_fails():
    assert any("hypothesis" in p for p in validate_plan(good_plan(hypothesis="  ")))
