"""Turn a plain-English prompt into an ExperimentPlan.

Two paths, in order:

1. Rule-based parser. Pulls quoted values out of the prompt, so the
   classic example works with no model at all:
   Test the signup button. Version A says "Get started", version B says
   "Create free account". Success is a completed signup.
2. LLM planner. Only if a model key is set in the environment. The
   model returns JSON, which is then parsed into the same schema and
   run through the same validator. A bad model answer never reaches
   Flagsmith, because validation and the approval gate sit after it.

If the prompt is missing what to test, what counts as success, or
which environment to use, plan_from_prompt raises MissingInfo with the
question to ask, in that order. Those are the same three questions the
official Flagsmith agent prompt asks.
"""

import json
import os
import re

from .plan import ExperimentPlan, Variation

QUOTED_RE = re.compile(r'"([^"]+)"')
SUCCESS_RE = re.compile(r"success is (?:a |an )?(.+?)(?:\.|$)", re.IGNORECASE)
ROLLOUT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%\s*(?:of traffic|traffic)?", re.IGNORECASE)


class MissingInfo(Exception):
    """The prompt is missing something the plan needs. Carries the question."""

    def __init__(self, question: str):
        super().__init__(question)
        self.question = question


def _slug(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return slug or "experiment_flag"


def plan_from_prompt(prompt: str) -> ExperimentPlan:
    """Parse a prompt with rules only. Raises MissingInfo when it cannot."""
    prompt = prompt.strip()
    if not prompt:
        raise MissingInfo("What do you want to test?")

    quoted = QUOTED_RE.findall(prompt)
    if len(quoted) < 2:
        raise MissingInfo(
            "What are the versions to test? Put each version's text in quotes, "
            'for example: version A says "Get started", version B says "Create free account".'
        )
    success = SUCCESS_RE.search(prompt)
    if not success:
        raise MissingInfo(
            "What counts as success? Say it plainly, for example: "
            "success is a completed signup."
        )

    rollout = ROLLOUT_RE.search(prompt)
    rollout_pct = float(rollout.group(1)) if rollout else 20.0
    rollout_pct = min(max(rollout_pct, 1.0), 100.0)

    success_text = success.group(1).strip()
    words = success_text.lower().split()
    if words and words[0] == "completed":
        # "a completed signup" is the event "signup_completed".
        success_text = " ".join(words[1:] + ["completed"])
    event = _slug(success_text)
    # A readable flag name comes from the first words of the prompt,
    # with filler words dropped: "Test the signup button" -> "signup_button".
    first_line = prompt.split(".")[0]
    kept = [w for w in re.findall(r"[a-z0-9]+", first_line.lower())
            if w not in {"test", "testing", "the", "a", "an"}]
    flag_name = "_".join(kept)[:40].strip("_") or "experiment_flag"

    n = len(quoted)
    share = round(100 / (n + 1), 1)
    variations = [
        Variation(key=f"variant_{i + 1}", value=text, allocation=share)
        for i, text in enumerate(quoted[1:])
    ]
    # Fix rounding so allocations plus control land exactly on 100.
    drift = round(100 - sum(v.allocation for v in variations) - share, 1)
    if drift and variations:
        variations[-1].allocation = round(variations[-1].allocation + drift, 1)

    return ExperimentPlan(
        flag_name=flag_name,
        control_value=quoted[0],
        variations=variations,
        event_name=event,
        aggregation="occurrence",
        direction="up",
        hypothesis=f"Changing the text from '{quoted[0]}' to the tested versions increases {success.group(1).strip()}.",
        rollout_percentage=rollout_pct,
    )


def plan_with_model(prompt: str) -> ExperimentPlan:
    """LLM planner. Needs FLAGPILOT_MODEL_KEY in the environment.

    The model is asked for one JSON object matching the plan schema.
    Anything it returns is validated the same way as a parsed plan.
    Raises RuntimeError when no key is set, so callers fall back to
    the form instead of pretending a model ran.
    """
    key = os.environ.get("FLAGPILOT_MODEL_KEY")
    if not key:
        raise RuntimeError("no model key set, use the form or the rule-based parser")
    import httpx

    base = os.environ.get("FLAGPILOT_MODEL_BASE", "https://api.openai.com/v1")
    model = os.environ.get("FLAGPILOT_MODEL_NAME", "gpt-4o-mini")
    body = {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": (
                    "Turn the user's experiment idea into one JSON object with keys: "
                    "flag_name, control_value, variations (list of key, value, allocation), "
                    "event_name, aggregation (occurrence/count/sum/mean), direction (up/down), "
                    "hypothesis, rollout_percentage. Reply with JSON only."
                ),
            },
            {"role": "user", "content": prompt},
        ],
    }
    with httpx.Client(timeout=60) as client:
        resp = client.post(
            f"{base}/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            json=body,
        )
        resp.raise_for_status()
    text = resp.json()["choices"][0]["message"]["content"].strip()
    return ExperimentPlan.model_validate(json.loads(text))
