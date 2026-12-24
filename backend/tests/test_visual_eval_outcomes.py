"""A selected question is not a generated/validated/rendered figure."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from visual_dataset_eval import figure_outcome


def draft(phase, count):
    return {"operation": "visuals", "phase": phase, "candidate_count": count}


@pytest.mark.parametrize("responses,validations,reviews,persisted,status", [
    ([draft("discovery", 0)], [], [], 0, "no_opportunity_selected"),
    ([draft("discovery", 1)], [], [], 0, "no_validated_response"),
    ([draft("discovery", 1), draft("drawing", 0)], [], [], 0, "empty_candidate"),
    ([draft("drawing", 1), draft("drawing", 0)], [], [], 0, "schema_or_evidence_rejected"),
    ([draft("drawing", 1)], [], [{"submitted": 1, "approved": 0}], 0, "review_unverified"),
    ([draft("drawing", 1)], [{"review_validated": True}], [{"submitted": 1, "approved": 0}], 0, "review_rejected"),
    ([draft("drawing", 1)], [], [{"submitted": 1, "approved": 1}], 0, "placement_rejected"),
    ([draft("drawing", 1)], [], [{"submitted": 1, "approved": 1}], 1, "figures"),
])
def test_last_reached_stage(responses, validations, reviews, persisted, status):
    assert figure_outcome([{"http": 200}], responses, validations, reviews, persisted) == status


def test_terminal_transport_failure_not_an_empty_or_rejected_figure():
    assert figure_outcome([{"http": 429}], [], [], [], 0) == "provider_failed"
    assert figure_outcome([{"http": 503}, {"http": 200}], [draft("discovery", 0)], [], [], 0) == "no_opportunity_selected"

def test_early_complete_candidate_is_not_mistaken_for_a_nomination():
    early = {**draft("discovery", 1), "proposal_count": 0, "early_candidates": 1}
    assert figure_outcome([{"http": 200}], [early], [], [], 0) == "schema_or_evidence_rejected"



def test_saved_presentation_modes_are_distinct():
    from visual_dataset_eval import persisted_modes
    assert persisted_modes([]) == {"in_place": 0, "appended": 0}
    assert persisted_modes([{"kind":"compare"}, {"kind":"position","presentation":{"mode":"replace"}}, {"kind":"flow","presentation":None}]) == {"in_place":1, "appended":2}
