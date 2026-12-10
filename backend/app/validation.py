"""Block: check every recommendation against the evidence before it is shown.

Spec
----
validate_recommendations(recs, candidates) -> list[Recommendation]

Input:  the Recommendations your workflow (or agent) wants to show, and the
        Candidates this request actually found.
Output: the same recommendations, unchanged, when every one is backed by the
        data. Otherwise raise EvidenceValidationError with a log message that
        says which recommendation and why.

Rules:
- opportunity_id must be one of the candidates.
- every source_id must belong to that same candidate's opportunity.
- title, location, delivery_mode and deadline must match the candidate's
  settled facts (None where the data says nothing).
- no opportunity recommended twice; at most 3 recommendations.
- a candidate whose availability is not "open" or "unknown" is never shown;
  an "unknown" one is shown only with eligibility_status "uncertain" and a
  caveat that says what is unknown.

A model can invent an ID, a source or a fact; this is where you catch it.

Check: checks/test_validation.py.
"""
from __future__ import annotations

from .models import Candidate
from .schemas import Recommendation
from .infrastructure.errors import EvidenceValidationError


def validate_recommendations(recs: list[Recommendation], candidates: list[Candidate]) -> list[Recommendation]:
    by_id = {c.opportunity.opportunity_id: c for c in candidates}
    if len(recs) > 3:
        raise EvidenceValidationError("More than three recommendations")
    seen = set()
    for rec in recs:
        c = by_id.get(rec.opportunity_id)
        if c is None or rec.opportunity_id in seen:
            raise EvidenceValidationError(f"Unknown or duplicate recommendation: {rec.opportunity_id}")
        seen.add(rec.opportunity_id)
        opp = c.opportunity
        if not rec.source_ids or not set(rec.source_ids) <= set(opp.source_ids):
            raise EvidenceValidationError(f"Unsupported sources for {rec.opportunity_id}")
        for field, actual in (("title", opp.value("title")), ("location", opp.value("city")),
                              ("delivery_mode", opp.value("delivery_mode")),
                              ("deadline", (opp.value("deadline_instant") or opp.value("deadline_date")))):
            expected = actual.isoformat() if hasattr(actual, "isoformat") else actual
            if getattr(rec, field) != expected:
                raise EvidenceValidationError(f"Unsupported {field} for {rec.opportunity_id}")
        if c.availability.state not in ("open", "unknown"):
            raise EvidenceValidationError(f"Unavailable recommendation: {rec.opportunity_id}")
        if c.availability.state == "unknown" and (rec.eligibility_status.value != "uncertain" or not rec.caveats):
            raise EvidenceValidationError(f"Unknown availability needs a caveat: {rec.opportunity_id}")
    return recs
