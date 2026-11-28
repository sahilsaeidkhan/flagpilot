"""Traffic simulator. SIMULATED TRAFFIC, always labelled as such.

This sends fake users, each with its own id like "sim-user-12", through
the sample signup app so a results view can be shown within minutes.
Every event it records is marked simulated, and every result it
produces carries the same label. Simulated traffic proves the pipeline
works. It does not prove a real product decision, and nothing in this
project should present it as if it does.

Chance to beat control is estimated the simple Bayesian way: each
version's conversion rate gets a Beta(1 + conversions, 1 + misses)
distribution and we count how often a variation draw beats a control
draw. It is an offline estimate in the same spirit as Flagsmith's
Bayesian results page, not a copy of their engine.
"""

import random

from .plan import ExperimentPlan
from .sampleapp import CONTROL_KEY, SampleSignupApp

SIMULATED_LABEL = "simulated traffic (offline, fake users, not real visitors)"


def chance_to_beat_control(control: dict, variation: dict,
                           rng: random.Random, draws: int = 4000) -> float:
    """Monte Carlo chance that the variation's true rate beats control's."""
    c_alpha = 1 + control["conversions"]
    c_beta = 1 + control["exposures"] - control["conversions"]
    v_alpha = 1 + variation["conversions"]
    v_beta = 1 + variation["exposures"] - variation["conversions"]
    wins = 0
    for _ in range(draws):
        if rng.betavariate(v_alpha, v_beta) > rng.betavariate(c_alpha, c_beta):
            wins += 1
    return wins / draws


def simulate(plan: ExperimentPlan, users: int = 600,
             control_rate: float = 0.10, variation_rate: float = 0.18,
             seed: int = 7) -> dict:
    """Run simulated users through both versions and build the results.

    Conversion rates are inputs on purpose: the demo wants a clear gap
    so a result shows in minutes, and the tests want one run that wins
    and one run that does not. The rates used are reported back in the
    results, never hidden.
    """
    rng = random.Random(seed)
    app = SampleSignupApp(plan)
    for i in range(users):
        user_id = f"sim-user-{i}"
        page = app.serve(user_id, simulated=True)
        rate = control_rate if page["variation_key"] == CONTROL_KEY else variation_rate
        if rng.random() < rate:
            app.signup(user_id, simulated=True)

    stats: dict[str, dict] = {}
    for key in [CONTROL_KEY] + [v.key for v in plan.variations]:
        stats[key] = {"key": key, "exposures": 0, "conversions": 0}
    for event in app.log.exposures():
        stats[event["variation_key"]]["exposures"] += 1
    for event in app.log.conversions():
        stats[event["variation_key"]]["conversions"] += 1
    for entry in stats.values():
        entry["rate"] = (entry["conversions"] / entry["exposures"]
                         if entry["exposures"] else 0.0)

    control = stats[CONTROL_KEY]
    variations = []
    for v in plan.variations:
        entry = dict(stats[v.key])
        entry["value"] = v.value
        entry["win_probability"] = chance_to_beat_control(control, entry, rng)
        entry["chance_to_beat_control"] = entry["win_probability"]
        entry["lift"] = (
            round((entry["rate"] - control["rate"]) / control["rate"] * 100, 1)
            if control["rate"] else 0.0
        )
        variations.append(entry)

    return {
        "simulated": True,
        "offline": True,
        "label": SIMULATED_LABEL,
        "event_name": plan.event_name,
        "users": users,
        "rates_used": {"control": control_rate, "variation": variation_rate},
        "control": control,
        "variations": variations,
        "events": app.log.events,
    }


def best_variation(results: dict) -> dict | None:
    variations = results.get("variations", [])
    if not variations:
        return None
    return max(variations, key=lambda v: v.get("chance_to_beat_control", 0))


def plain_english(results: dict) -> str:
    """The results view in words a non specialist can act on."""
    lines = [
        f"Results from {SIMULATED_LABEL}.",
        f"Success event: {results['event_name']}. "
        f"{results['users']} simulated users were split by the plan allocations.",
    ]
    control = results["control"]
    lines.append(
        f"Control: {control['conversions']} signups out of "
        f"{control['exposures']} views ({control['rate']:.1%})."
    )
    for v in results["variations"]:
        lines.append(
            f"Variation '{v['key']}' ({v['value']}): {v['conversions']} signups "
            f"out of {v['exposures']} views ({v['rate']:.1%}), "
            f"lift {v['lift']:+.1f}% against control, "
            f"chance to beat control {v['chance_to_beat_control']:.0%}."
        )
    best = best_variation(results)
    if best is None:
        lines.append("No variation ran, so there is nothing to decide yet.")
    elif best["chance_to_beat_control"] >= 0.95:
        lines.append(
            f"Verdict: '{best['key']}' is past the 95% line. FlagPilot can "
            "recommend rolling it out, and gate 4 can allow it once a human confirms."
        )
    elif best["chance_to_beat_control"] >= 0.80:
        lines.append(
            f"Verdict: '{best['key']}' is ahead but not past the 95% line. "
            "Wait for more data, do not roll out."
        )
    else:
        lines.append(
            "Verdict: inconclusive. No variation is clearly beating control. "
            "Wait, do not roll out."
        )
    return "\n".join(lines)
