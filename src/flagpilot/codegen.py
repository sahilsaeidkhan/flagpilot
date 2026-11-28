"""Generate the SDK integration snippet for a plan.

Python first (Flagsmith SDK 6.3.0+), JavaScript second if time allows.
The snippet is shown as a diff for gate 2 approval. No file is written
before the user approves it.
"""

from .plan import ExperimentPlan


def python_snippet(plan: ExperimentPlan, environment_key: str = "YOUR_ENVIRONMENT_KEY") -> str:
    lines = [
        "from flagsmith import Flagsmith",
        "",
        "flagsmith = Flagsmith(environment_key="
        f'"{environment_key}")',
        "",
        "# Identify the user once, use the same id for exposures and conversions.",
        'flagsmith.identify("user-123")',
        "",
        "# Where the change is shown: serve the version and record an exposure.",
        f'variant = flagsmith.get_experiment_flag("{plan.flag_name}")',
        "if variant == " + repr(plan.control_value) + ":",
        "    show_control()",
    ]
    for v in plan.variations:
        lines.append(f"elif variant == {v.value!r}:")
        lines.append(f"    show_{v.key}()")
    lines += [
        "",
        "# Where success happens: track the exact event the metric counts.",
        f'flagsmith.track_event("{plan.event_name}")',
        "",
        "# Flush before the app exits, or the last batch never arrives.",
        "flagsmith.flush()",
    ]
    return "\n".join(lines) + "\n"


def reporter_summary(results: dict) -> str:
    """Turn a results payload into one plain-English verdict line."""
    variations = results.get("variations", []) if isinstance(results, dict) else []
    if not variations:
        return "No results yet, or the experiment has not collected enough data. Wait, do not roll out."
    best = max(variations, key=lambda v: v.get("win_probability", 0))
    prob = best.get("win_probability", 0)
    lift = best.get("lift", 0)
    if prob >= 0.95:
        return (
            f"Roll out '{best.get('key')}'. It beats control by about {lift}% "
            f"with a {prob:.0%} chance of winning. This still needs a human approval."
        )
    if prob >= 0.80:
        return (
            f"'{best.get('key')}' is ahead by about {lift}% ({prob:.0%} chance), "
            "but not past the 95% line yet. Wait for more data."
        )
    return "Inconclusive so far. No variation is clearly winning. Wait, do not roll out."
