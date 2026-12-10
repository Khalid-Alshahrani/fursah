"""Block: does an opportunity fit what the user asked for and who they are?

Spec
----
check_constraints(opp, filters, profile) -> ConstraintResult

Input:  an Opportunity, the SearchFilters from understanding, and the
        UserProfile from the request (schemas.py).
Output: verdict "fits", "fails" or "unknown", with `reasons` (why it fails),
        `unknowns` (which fields the data does not state) and
        `missing_profile_fields` (what the user would need to tell us).

Rules of meaning (the check tests each one):
- City: fits when the city is one the user asked for, or the opportunity can be
  joined remotely (online, or remote participation allowed and attendance not
  required). No city stated and not remote -> unknown.
- Type and delivery mode: must be one asked for, when any were asked for.
  A type in `excluded_types` fails.
- Dates: the opportunity must fall inside available_from..available_to when
  either is given. A missing start or end date -> unknown, not fits.
- Budget: an unknown fee is not free. fee_sar missing -> unknown; fee_sar over
  max_budget_sar -> fails; 0 fits any budget.
- Duration: over max_duration_days fails; missing -> unknown.
- Skills: required_skills `[]` means none are needed -> fits. `None` means the
  announcement does not say -> unknown. A required skill the profile lacks
  fails; profile.skills None means the user has not said -> put "skills" in
  missing_profile_fields.
- Eligibility (who may apply) is not registration status. Registration is the
  availability block's job; do not check it here.
- A field in `opp.conflicts` that a filter depends on -> unknown.
- Overall: any fail -> "fails"; else any unknown -> "unknown"; else "fits".

Check: checks/test_constraints.py.
"""
from __future__ import annotations

from ..models import ConstraintResult, Opportunity, SearchFilters
from ..schemas import UserProfile


def check_constraints(opp: Opportunity, filters: SearchFilters, profile: UserProfile) -> ConstraintResult:
    reasons: list[str] = []; unknowns: list[str] = []; missing: list[str] = []
    def fail(reason): reasons.append(reason)
    def unknown(field):
        if field not in unknowns: unknowns.append(field)
    def conflict(field): return field in opp.conflicts
    typ, city, mode = opp.value("opportunity_type"), opp.value("city"), opp.value("delivery_mode")
    if filters.opportunity_types:
        if conflict("opportunity_type") or typ is None: unknown("opportunity_type")
        elif typ not in filters.opportunity_types: fail("type_not_requested")
    if typ and typ in filters.excluded_types: fail("type_excluded")
    if filters.delivery_modes:
        if conflict("delivery_mode") or mode is None: unknown("delivery_mode")
        elif mode not in filters.delivery_modes: fail("delivery_not_requested")
    if filters.cities:
        remote = mode == "online" or (opp.value("remote_participation_allowed") is True and opp.value("physical_attendance_required") is not True)
        if not remote:
            if conflict("city") or city is None: unknown("city")
            elif not any(c in city or city in c for c in filters.cities): fail("location_not_preferred")
    if filters.available_from or filters.available_to:
        start, end = opp.value("start_date"), opp.value("end_date")
        if filters.available_from:
            if conflict("start_date") or start is None: unknown("start_date")
            elif start < filters.available_from: fail("outside_dates")
        if filters.available_to:
            if conflict("end_date") or end is None: unknown("end_date")
            elif end > filters.available_to: fail("outside_dates")
    fee = opp.value("fee_sar")
    if filters.max_budget_sar is not None:
        if conflict("fee_sar") or fee is None: unknown("fee_sar")
        elif fee > filters.max_budget_sar: fail("over_budget")
    duration = opp.value("duration_days")
    if filters.max_duration_days is not None:
        if conflict("duration_days") or duration is None: unknown("duration_days")
        elif duration > filters.max_duration_days: fail("duration_too_long")
    skills = opp.value("required_skills")
    if skills is None or conflict("required_skills"):
        unknown("required_skills")
    elif skills and profile.skills is None:
        unknown("required_skills"); missing.append("skills")
    else:
        user = {s.name.casefold() for s in profile.skills or []}
        if any(s.casefold() not in user for s in skills): fail("required_skill_missing")
    verdict = "fails" if reasons else "unknown" if unknowns else "fits"
    return ConstraintResult(verdict, reasons, unknowns, missing)
