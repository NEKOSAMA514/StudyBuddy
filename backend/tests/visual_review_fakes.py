"""Compatibility for existing synthetic editorial verdict fixtures only."""
from copy import deepcopy


def observed_review(value, payload):
    """Express old test fixture verdicts as the new independent response shape.

    This is deliberately confined to mocked reviewers; production cannot approve
    missing comparisons. Malformed ids, missing rows and answers stay malformed.
    """
    if not isinstance(value, dict):
        return value
    value = deepcopy(value)
    for decision in value.get("editorial", []):
        if not isinstance(decision, dict) or decision.get("id") not in payload.get("rendering", {}) or "comparison" in decision:
            continue
        verdict = decision.get("verdict")
        if verdict not in {"diagram_clearer", "text_clearer", "unclear"}:
            continue
        marks = payload["rendering"][decision["id"]]["visible_marks"][:2]
        decision["comparison"] = {"prose_actions": ["read", "align"] if verdict == "diagram_clearer" else ["read"],
                                  "prose_quotes": [payload["reader_prose"][:40]], "prose_task": "Synthetic reader action.",
                                  "diagram_actions": ["read"], "diagram_marks": marks,
                                  "encoding": "position" if verdict == "diagram_clearer" else "text_only",
                                  "diagram_task": "Synthetic visual action.", "complete": verdict != "unclear",
                                  "extra_effort": False, "misleading": False}
    return value
