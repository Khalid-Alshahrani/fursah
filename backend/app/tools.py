"""Block: the actions your code or an agent may take.

Every tool returns plain JSON-ready dicts and names the source_ids behind
what it returns, so a later step (or a grader) can check them. An agent sees
only what a tool returns: put the facts it needs, with their quotes, in the
result.

Spec
----
search_opportunities(repository, filters, profile, now, top_k=10) -> list[dict]
    Run the rules and the ranking: availability (rules.availability),
    constraints (rules.constraints), then search.retrieval on filters.topic.
    Leave out what cannot be registered for or fails a constraint; keep
    "unknown" ones and say so. Each item: opportunity_id, title, source_ids,
    availability state and reason, constraint verdict, unknowns, score. Use
    these exact keys: opportunity_id, title, source_ids, availability_state,
    availability_reason, constraint_verdict, unknowns, score.

get_opportunity_details(opportunity_id, candidates) -> dict
    The settled facts of one candidate, each with its quote and source_id.
    An opportunity_id that is not among `candidates` (the ones this request
    found) raises ToolExecutionError: a tool never reaches outside the search.
    Shape: opportunity_id, source_ids and facts, where facts maps a field name
    to {value, quote, source_id}. Dates are written as ISO text. A field the
    data does not state is left out of facts: an unknown fee is not 0.

check_deadline(repository, opportunity_id, now) -> dict
    opportunity_id, state, reason, can_register, source_ids.
    An unknown ID raises ToolExecutionError.

Check: checks/test_tools.py.
"""
from __future__ import annotations

from datetime import datetime

from .models import Candidate, SearchFilters
from .repository import OpportunityRepository
from .schemas import UserProfile
from .rules.availability import availability
from .rules.constraints import check_constraints
from .search.retrieval import search
from .infrastructure.errors import ToolExecutionError


def search_opportunities(repository: OpportunityRepository, filters: SearchFilters, profile: UserProfile,
                         now: datetime, top_k: int = 10) -> list[dict]:
    candidates = []
    for opp in repository.all():
        avail = availability(opp, now)
        if avail.state not in ("open", "unknown"): continue
        if (avail.state == "unknown" and "registration_status" in opp.conflicts
                and {"closed", "full", "cancelled"} & set(opp.conflict_values.get("registration_status", []))):
            # An unresolved conflict containing an explicit closed state is
            # conservatively removed before retrieval and weighted ranking.
            continue
        verdict = check_constraints(opp, filters, profile)
        if verdict.verdict == "fails": continue
        candidates.append(Candidate(opp, avail, verdict))
    ranked = search(filters.topic, candidates, top_k)
    return [{"opportunity_id": c.opportunity.opportunity_id,
             "title": c.opportunity.value("title") or "",
             "source_ids": c.opportunity.source_ids,
             "availability_state": c.availability.state,
             "availability_reason": c.availability.reason,
             "constraint_verdict": c.constraints.verdict,
             "unknowns": c.constraints.unknowns,
             "score": c.score} for c in ranked]


def get_opportunity_details(opportunity_id: str, candidates: list[Candidate]) -> dict:
    c = next((c for c in candidates if c.opportunity.opportunity_id == opportunity_id), None)
    if c is None: raise ToolExecutionError("Opportunity is outside this search")
    facts = {}
    for name, fact in c.opportunity.facts.items():
        value = fact.value.isoformat() if hasattr(fact.value, "isoformat") else fact.value
        facts[name] = {"value": value, "quote": fact.quote,
                       "source_id": next((a.source_id for a in c.opportunity.announcements
                                          if a.content.find(fact.quote) >= 0), c.opportunity.source_ids[0])}
    return {"opportunity_id": opportunity_id, "source_ids": c.opportunity.source_ids, "facts": facts}


def check_deadline(repository: OpportunityRepository, opportunity_id: str, now: datetime) -> dict:
    opp = repository.get(opportunity_id)
    if opp is None: raise ToolExecutionError("Unknown opportunity")
    result = availability(opp, now)
    return {"opportunity_id": opportunity_id, "state": result.state, "reason": result.reason,
            "can_register": result.can_register, "source_ids": opp.source_ids}


def check_eligibility(opportunity_id: str, candidates: list[Candidate], profile: UserProfile) -> dict:
    """Assess only explicit entry requirements; unknown source rules stay uncertain."""
    c=next((c for c in candidates if c.opportunity.opportunity_id==opportunity_id),None)
    if c is None: raise ToolExecutionError("Opportunity is outside this search")
    requirements=c.opportunity.value("mandatory_requirements")
    sources=c.opportunity.source_ids
    if not requirements:
        if "mandatory_requirements" in c.opportunity.conflicts:
            return {"opportunity_id":opportunity_id,"state":"uncertain","reason":"تختلف الإعلانات حول شروط الأهلية.","source_ids":sources}
        return {"opportunity_id":opportunity_id,"state":"confirmed","reason":"لا توجد شروط إلزامية مذكورة في البيانات.","source_ids":sources}
    text=" ".join(map(str,requirements))
    # Only confirm the profile fields explicitly covered by a simple stated criterion.
    if "السنة الأخيرة" in text and profile.education_level:
        if "السنة الأخيرة" not in profile.education_level:
            return {"opportunity_id":opportunity_id,"state":"ineligible","reason":"يشترط الإعلان أن يكون المتقدم في السنة الأخيرة.","source_ids":sources}
    elif any(term in text for term in ("طالباً", "طالب", "تخصص ذي صلة")):
        return {"opportunity_id":opportunity_id,"state":"uncertain","reason":"تتطلب الشروط معلومة دراسية غير مكتملة في الملف.","source_ids":sources}
    return {"opportunity_id":opportunity_id,"state":"confirmed","reason":"لا يظهر تعارض بين الملف والشروط المذكورة.","source_ids":sources}


def get_sources(opportunity_id: str, candidates: list[Candidate]) -> dict:
    """Return the original source text belonging to a searched candidate."""
    c=next((c for c in candidates if c.opportunity.opportunity_id==opportunity_id),None)
    if c is None: raise ToolExecutionError("Opportunity is outside this search")
    return {"opportunity_id":opportunity_id,"sources":[{"source_id":a.source_id,"source_name":a.facts.get("organizer").value if a.facts.get("organizer") else None,"published_at":a.published_at.isoformat(),"content":a.content} for a in c.opportunity.announcements]}
