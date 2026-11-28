"""Plain-code checks on an experiment plan. No AI in the safety path.

A plan that fails a check is sent back with the problem named, never
quietly fixed. The checks catch the three quiet mistakes that waste a
whole test: a variation with no key, an event name that does not match
what the code sends, and allocations that do not add up.
"""

import re

from .plan import AGGREGATIONS, DIRECTIONS, ExperimentPlan

FLAG_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")
EVENT_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")


def validate_plan(plan: ExperimentPlan) -> list[str]:
    """Return the list of problems with a plan. Empty means it passes."""
    problems: list[str] = []

    if not FLAG_NAME_RE.match(plan.flag_name):
        problems.append(
            f"flag name '{plan.flag_name}' must start with a lowercase "
            "letter and contain only lowercase letters, digits and _"
        )
    if plan.flag_name == "control":
        problems.append("'control' is a reserved word in Flagsmith, it cannot be a flag name")
    if not plan.control_value.strip():
        problems.append("control value is empty")
    if plan.control_value.strip() == "control":
        problems.append("'control' is reserved, it cannot be a flag value either")

    keys = [v.key for v in plan.variations]
    values = [v.value for v in plan.variations]
    if len(set(keys)) != len(keys):
        problems.append(f"variation keys must be unique, got {keys}")
    if len(set(values)) != len(values):
        problems.append(f"variation values must be unique, got {values}")
    for v in plan.variations:
        if not v.key.strip():
            problems.append(f"variation '{v.value}' has no key, Flagsmith would record no exposures for it")
        if not v.value.strip():
            problems.append(f"variation with key '{v.key}' has no value")
        if v.allocation <= 0:
            problems.append(f"variation '{v.key}' has allocation {v.allocation}, it must be above 0")

    total = sum(v.allocation for v in plan.variations)
    if total >= 100:
        problems.append(
            f"variation allocations add up to {total}, control would get "
            f"{100 - total} or less, so nothing is left for the control"
        )

    if not EVENT_NAME_RE.match(plan.event_name):
        problems.append(
            f"event name '{plan.event_name}' must start with a lowercase "
            "letter and contain only lowercase letters, digits and _; "
            "it has to match exactly what the app sends"
        )
    if plan.aggregation not in AGGREGATIONS:
        problems.append(f"aggregation must be one of {AGGREGATIONS}, got '{plan.aggregation}'")
    if plan.direction not in DIRECTIONS:
        problems.append(f"direction must be 'up' or 'down', got '{plan.direction}'")
    if not plan.hypothesis.strip():
        problems.append("hypothesis is empty, write down what you expect to happen and why")
    if not (1 <= plan.rollout_percentage <= 100):
        problems.append(f"rollout must be between 1 and 100, got {plan.rollout_percentage}")
    if not plan.environment.strip():
        problems.append("environment is empty")
    return problems


def is_valid(plan: ExperimentPlan) -> bool:
    return not validate_plan(plan)
