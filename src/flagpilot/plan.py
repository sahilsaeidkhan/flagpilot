"""The experiment plan: the structured form of a plain-English prompt.

A plan is the one thing every later step works from. It is checked by
plain code in validator.py, shown to a human as a card, and only then
sent to Flagsmith. No secrets live in a plan.
"""

from pydantic import BaseModel, Field

AGGREGATIONS = ("occurrence", "count", "sum", "mean")
DIRECTIONS = ("up", "down")


class Variation(BaseModel):
    """One version of the flag. Every variation needs a key and a value.

    Flagsmith records no exposures for a variation without a key, so a
    keyless variation would silently collect nothing. The validator
    rejects plans that have one.
    """

    key: str
    value: str
    allocation: float = Field(ge=0, le=100)


class ExperimentPlan(BaseModel):
    """A complete, checkable experiment plan."""

    flag_name: str
    control_value: str
    variations: list[Variation] = Field(min_length=1)
    event_name: str
    aggregation: str = "occurrence"
    direction: str = "up"
    hypothesis: str
    rollout_percentage: float = Field(ge=1, le=100, default=20)
    environment: str = "Development"
    project: str = "FlagPilot"

    @property
    def control_allocation(self) -> float:
        """Control gets whatever the variations do not take."""
        return 100 - sum(v.allocation for v in self.variations)
