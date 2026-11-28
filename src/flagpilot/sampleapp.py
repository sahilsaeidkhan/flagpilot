"""The sample signup app: a tiny page the experiment runs on.

Small on purpose, similar in spirit to the organisers' Overlap example.
The tested text from the plan is served as the page headline and on the
signup button, in two versions: the control value and each variation.
Which version a user sees is decided by the plan allocations, bucketed
by user id, so the same user keeps seeing the same version, the way
Flagsmith buckets identities.

Every view records an exposure. Every signup records one conversion
with the plan's event name, the exact string the metric counts
(for the example plan that is "signup_completed"). Exposures and
conversions use the same user id, or the numbers join up to nothing.

This app records events in memory. In live mode the same two moments
(view, signup) are where the Flagsmith SDK calls from codegen.py go.
"""

import hashlib

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from .plan import ExperimentPlan

CONTROL_KEY = "control"


class EventLog:
    """Exposures and conversions, in order. Simulated events are marked."""

    def __init__(self):
        self.events: list[dict] = []

    def record(self, kind: str, user_id: str, variation_key: str,
               event_name: str | None = None, simulated: bool = False) -> dict:
        entry = {
            "kind": kind,
            "user_id": user_id,
            "variation_key": variation_key,
            "event_name": event_name,
            "simulated": simulated,
        }
        self.events.append(entry)
        return entry

    def exposures(self) -> list[dict]:
        return [e for e in self.events if e["kind"] == "exposure"]

    def conversions(self) -> list[dict]:
        return [e for e in self.events if e["kind"] == "conversion"]


class SampleSignupApp:
    def __init__(self, plan: ExperimentPlan, log: EventLog | None = None):
        self.plan = plan
        self.log = log or EventLog()
        self._seen: dict[str, str] = {}

    def assign(self, user_id: str) -> dict:
        """Pick the version for a user. Deterministic: same id, same version."""
        digest = hashlib.md5(user_id.encode()).hexdigest()
        bucket = (int(digest[:8], 16) % 1000) / 10.0  # 0.0 to 99.9
        options = [(CONTROL_KEY, self.plan.control_value, self.plan.control_allocation)]
        options += [(v.key, v.value, v.allocation) for v in self.plan.variations]
        edge = 0.0
        for key, value, allocation in options:
            edge += allocation
            if bucket < edge:
                return {"key": key, "value": value}
        return {"key": options[-1][0], "value": options[-1][1]}

    def serve(self, user_id: str, simulated: bool = False) -> dict:
        """Show the page to a user and record the exposure."""
        version = self.assign(user_id)
        self._seen[user_id] = version["key"]
        self.log.record("exposure", user_id, version["key"], simulated=simulated)
        return {
            "user_id": user_id,
            "variation_key": version["key"],
            "headline": version["value"],
            "button_text": version["value"],
            "event_name": self.plan.event_name,
        }

    def signup(self, user_id: str, simulated: bool = False) -> dict:
        """Record a completed signup under the plan's exact event name."""
        key = self._seen.get(user_id) or self.assign(user_id)["key"]
        return self.log.record(
            "conversion", user_id, key,
            event_name=self.plan.event_name, simulated=simulated,
        )

    def render_html(self, user_id: str) -> str:
        page = self.serve(user_id)
        return (
            "<!doctype html><html><head>"
            f"<title>{self.plan.flag_name}</title></head><body>"
            f"<h1>{page['headline']}</h1>"
            f'<form method="post" action="/signup?user={user_id}">'
            f"<button type=\"submit\">{page['button_text']}</button>"
            "</form>"
            f"<!-- variation: {page['variation_key']}, "
            f"conversion event: {page['event_name']} -->"
            "</body></html>"
        )


def create_sample_app(plan: ExperimentPlan) -> FastAPI:
    """The sample app as a runnable web page, for trying it by hand."""
    sample = SampleSignupApp(plan)
    web = FastAPI(title="FlagPilot sample signup app")
    web.state.sample = sample

    @web.get("/", response_class=HTMLResponse)
    def home(user: str = "visitor-1") -> str:
        return sample.render_html(user)

    @web.post("/signup")
    def do_signup(user: str = "visitor-1") -> dict:
        event = sample.signup(user)
        return {"recorded": event["event_name"], "variation_key": event["variation_key"]}

    return web
