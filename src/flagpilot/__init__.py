"""FlagPilot: an AI agent that runs a Flagsmith experiment lifecycle.

The agent proposes, a human approves anything that changes something.
Four gates: plan, code, start, rollout. Nothing is created in Flagsmith
before gate 1 is approved.
"""

__version__ = "0.1.0"
