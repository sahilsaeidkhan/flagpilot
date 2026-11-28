"""Gate 3 (start) and gate 4 (rollout) checks, shared by the service
and the Streamlit UI so both refuse and allow in exactly the same way.

Gate 3: starting an experiment locks the flag, so a plain "yes" is not
enough. The caller has to confirm explicitly, knowing it locks.

Gate 4: a winner may only roll out at or past a 95% chance to beat
control, the line Flagsmith itself recommends. Below that line the
gate refuses and says why, with the actual number in the reason.
"""

ROLLOUT_THRESHOLD = 0.95


def start_refusal(confirmed: bool) -> str | None:
    """Reason gate 3 refuses, or None when the start may go ahead."""
    if not confirmed:
        return (
            "gate 3 needs an explicit confirmation: starting this experiment "
            "locks the flag, so it cannot be edited while the test runs"
        )
    return None


def rollout_refusal(chance_to_beat_control: float | None, confirmed: bool) -> str | None:
    """Reason gate 4 refuses, or None when the rollout may go ahead."""
    if chance_to_beat_control is None:
        return "gate 4 has no results to judge yet, so there is nothing to roll out"
    if chance_to_beat_control < ROLLOUT_THRESHOLD:
        return (
            f"gate 4 refused: the best variation has a "
            f"{chance_to_beat_control:.0%} chance to beat control, below the "
            f"{ROLLOUT_THRESHOLD:.0%} line. Wait for more data"
        )
    if not confirmed:
        return (
            "gate 4 needs an explicit confirmation from a human before "
            "the winner is rolled out"
        )
    return None
