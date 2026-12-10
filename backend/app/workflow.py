"""The design layer: turn a request into a reply, your way.

Call the blocks in any order, directly in code or through one or several
agents that use the tools. Write your choice in backend/DESIGN.md.

Spec
----
async discover(request, deps) -> DiscoveryResponse
    request: DiscoveryRequest (schemas.py): query, profile, constraints,
             request_id, constraint_resolution.
    deps:    AppDependencies: settings, repository, tracer, now (the fixed
             today), extras (yours).
    Reply with exactly one status (schemas.DiscoveryResponse enforces it):
    - ok:         1 to 3 recommendations, each validated (validation.py).
    - no_match:   nothing fits; say why in `message`.
    - needs_info: the query and the form conflict, or a required profile field
                  is missing; list them in `missing_fields`, set
                  constraint_conflict when it is a conflict.
    - error:      raise an error from infrastructure/errors.py instead; the
                  server builds the reply.
    Echo request.request_id. Finish within settings.workflow_timeout_seconds
    (raise WorkflowTimeoutError otherwise). Use deps.now for "today".

application_is_ready(deps) -> bool
    True when your design can answer: for example, the model key is set and
    the repository is ready. The server's /ready check calls it.

Check: the 24 cases in evals/ (python -m evals.run_eval) and
checks/test_workflow_contract.py.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any, TypedDict
from .llm.client import ModelClient
from .models import Candidate
from .tools import search_opportunities, check_eligibility
from .understanding.request_reading import read_request, fallback_read_request
from .schemas import DiscoveryStatus, Recommendation, EligibilityStatus
from .infrastructure.errors import WorkflowTimeoutError, FursahError
from .rules.availability import availability
from .rules.constraints import check_constraints
from .search.retrieval import search
from .validation import validate_recommendations
from dataclasses import dataclass, field
from .state import WorkflowState

class GraphState(TypedDict):
    response: Any


UNKNOWN_CAVEATS = {
    "required_skills": "لم يوضح الإعلان المهارات المطلوبة.",
    "fee_sar": "رسوم المشاركة غير مذكورة في الإعلان.",
    "city": "لم يحدد الإعلان المدينة.",
    "delivery_mode": "لم يحدد الإعلان طريقة المشاركة.",
    "opportunity_type": "لم يحدد الإعلان نوع الفرصة.",
    "duration_days": "مدة النشاط غير مذكورة بوضوح.",
    "start_date": "تاريخ بداية النشاط غير مذكور.",
    "end_date": "تاريخ نهاية النشاط غير مذكور.",
    "dates": "تواريخ النشاط غير مكتملة في الإعلان.",
}


def _humanize_unknowns(fields: list[str]) -> list[str]:
    return [UNKNOWN_CAVEATS.get(field, "لم تتوفر معلومات كافية عن أحد شروط الفرصة.") for field in fields]
from .infrastructure.dependencies import AppDependencies
from .schemas import DiscoveryRequest, DiscoveryResponse


async def discover(request: DiscoveryRequest, deps: AppDependencies) -> DiscoveryResponse:
    async def run():
        state=WorkflowState(request_id=request.request_id or "request",user_profile=request.profile.model_dump(mode="json"),
            query=request.query,reference_time=deps.now)
        client=deps.extras.get("model_client") or ModelClient(deps.settings.openrouter_api_key,deps.settings.model,deps.settings.model_timeout_seconds)
        if not deps.settings.openrouter_api_key or not deps.settings.model:
            filters=fallback_read_request(request.query,request.profile,request.constraints,
                deps.settings.data_dir,request.constraint_resolution)
        else:
            try:
                filters=await asyncio.to_thread(read_request,request.query,request.profile,request.constraints,client,request.constraint_resolution)
            except FursahError:
                filters=fallback_read_request(request.query,request.profile,request.constraints,
                    deps.settings.data_dir,request.constraint_resolution)
        if filters.conflicts:
            state.filters=filters.model_dump() if hasattr(filters,"model_dump") else filters.__dict__
            state.current_step="input_guard"; state.status="needs_info"
            return DiscoveryResponse(request_id=request.request_id or "request",status=DiscoveryStatus.NEEDS_INFO,
                message="يتعارض الطلب مع الفلاتر المحددة. أيهما تفضل؟",missing_fields=filters.conflicts,
                constraint_conflict=True,interpreted_filters=filters.readable)
        result=search_opportunities(deps.repository,filters,request.profile,deps.now,top_k=30)
        state.filters=filters.__dict__.copy(); state.candidates=result; state.current_step="deterministic_eligibility"
        if not result:
            state.status="no_match"
            return DiscoveryResponse(request_id=request.request_id or "request",status=DiscoveryStatus.NO_MATCH,
                message="لم نعثر على فرص مناسبة وفق الشروط الحالية.",interpreted_filters=filters.readable)
        # Weighted scoring: topic 50%, skills 25%, interests 15%, preferences 10%.
        scored=[]
        for row in result:
            opp=deps.repository.get(row["opportunity_id"])
            skillset={s.name.casefold() for s in (request.profile.skills or [])}
            required={s.casefold() for s in (opp.value("required_skills") or [])}
            skill=1.0 if required and required <= skillset else 0.5 if not required else 0.0
            hay=(str(opp.value("title") or "")+" "+" ".join(a.content for a in opp.announcements)).casefold()
            interests=request.profile.interests or []
            interest= sum(1 for x in interests if x.casefold() in hay)/max(len(interests),1) if interests else 0
            preference=1.0 if row["constraint_verdict"]=="fits" else 0.5
            score=50*(row["score"]/100)+25*skill+15*interest+10*preference
            scored.append((score,opp))
        scored.sort(key=lambda x:(-x[0],x[1].opportunity_id))
        candidates=[Candidate(opp,availability(opp,deps.now),check_constraints(opp,filters,request.profile)) for _,opp in scored]
        recs=[]
        for score,opp in scored[:3]:
            cand=next(c for c in candidates if c.opportunity.opportunity_id==opp.opportunity_id)
            eligibility=check_eligibility(opp.opportunity_id,candidates,request.profile)
            if eligibility["state"]=="ineligible": continue
            deadline=opp.value("deadline_instant") or opp.value("deadline_date")
            recs.append(Recommendation(evidence_version=','.join(opp.source_ids),opportunity_id=opp.opportunity_id,
                title=opp.value("title") or "فرصة",opportunity_type=opp.value("opportunity_type"),location=opp.value("city"),
                delivery_mode=opp.value("delivery_mode"),deadline=deadline.isoformat() if deadline else None,
                application_status=cand.availability.state,
                eligibility_status=EligibilityStatus.UNCERTAIN if cand.availability.state=="unknown" or cand.constraints.verdict=="unknown" or eligibility["state"]=="uncertain" else EligibilityStatus.CONFIRMED,
                reason="تتوافق هذه الفرصة مع موضوع بحثك والبيانات المتاحة.",
                caveats=([cand.availability.reason] if cand.availability.state=="unknown" else [])+_humanize_unknowns(cand.constraints.unknowns)+([eligibility["reason"]] if eligibility["state"]=="uncertain" else []),
                source_ids=opp.source_ids,relevance_score=max(0,min(100,score)),next_action="تحقق من التفاصيل قبل التقديم"))
        if not recs:
            return DiscoveryResponse(request_id=request.request_id or "request",status=DiscoveryStatus.NO_MATCH,
                message="لا توجد فرص تستوفي شروط الأهلية المذكورة في البيانات.",interpreted_filters=filters.readable)
        if deps.settings.openrouter_api_key and deps.settings.model and recs:
            explanation_schema={"type":"object","properties":{"explanations":{"type":"array","items":{"type":"object","properties":{"opportunity_id":{"type":"string"},"reason":{"type":"string"}},"required":["opportunity_id","reason"],"additionalProperties":False}}},"required":["explanations"],"additionalProperties":False}
            facts=[{"opportunity_id":r.opportunity_id,"title":r.title,"city":r.location,"mode":r.delivery_mode,
                    "deadline":r.deadline,"source_ids":r.source_ids,
                    "availability":next(c.availability.reason for c in candidates if c.opportunity.opportunity_id==r.opportunity_id)} for r in recs]
            try:
                generated=await asyncio.to_thread(client.complete,[
                    {"role":"system","content":"اكتب تفسيراً موجزاً بالعربية لكل توصية اعتماداً حصراً على الحقول المقدمة. لا تضف معلومة أو شرطاً غير موجود. أعد JSON."},
                    {"role":"user","content":json.dumps(facts,ensure_ascii=False)}],explanation_schema)
                by_id={item["opportunity_id"]:item["reason"].strip() for item in generated["explanations"]}
                for rec in recs:
                    reason=by_id.get(rec.opportunity_id)
                    if reason and rec.title in reason: rec.reason=reason
            except (FursahError,KeyError,TypeError,ValueError):
                pass
        validate_recommendations(recs,candidates)
        state.recommendations=[r.model_dump(mode="json") for r in recs]; state.status="ok"; state.current_step="final_evidence_guard"
        return DiscoveryResponse(request_id=request.request_id or "request",status=DiscoveryStatus.OK,
            message="وجدنا فرصاً قد تناسب طلبك.",recommendations=recs,interpreted_filters=filters.readable)
    try:
        async def execute_graph():
            try:
                from langgraph.graph import END, StateGraph
                async def discovery_node(_state: GraphState):
                    return {"response": await run()}
                graph=StateGraph(GraphState)
                graph.add_node("single_agent_discovery",discovery_node)
                graph.set_entry_point("single_agent_discovery")
                graph.add_edge("single_agent_discovery",END)
                result=await graph.compile().ainvoke({"response":None})
                return result["response"]
            except ImportError:
                return await run()
        return await asyncio.wait_for(execute_graph(),timeout=min(deps.settings.workflow_timeout_seconds,15))
    except asyncio.TimeoutError as exc: raise WorkflowTimeoutError() from exc


def application_is_ready(deps: AppDependencies) -> bool:
    return bool(deps.repository.is_ready())
