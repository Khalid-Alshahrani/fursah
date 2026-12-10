"""Block: load your prepared store and answer lookups.

Spec
----
OpportunityRepository(data_dir)        data_dir is the project's data/ folder;
                                       your store is in data_dir / "prepared".
  is_ready() -> bool                   True when the store loads. The server's
                                       /ready check calls it; never raise here.
  all() -> list[Opportunity]           every opportunity.
  skipped() -> dict[str, str]          source_id -> why it is not in any
                                       opportunity (may be empty).
  get(opportunity_id) -> Opportunity | None
  get_details(opportunity_id, now) -> OpportunityDetailsResponse | None
                                       what the details page shows; None for an
                                       unknown ID (the server answers 404).

Rules:
- Load once and keep it in memory; the server creates one repository.
- get_details fills OpportunityDetailsResponse (schemas.py) from the settled
  facts: unknown fields stay None, `source_ids` lists every announcement,
  `application_status` comes from rules.availability, `data_warnings` lists
  conflicts in words a user understands.

Check: checks/test_repository.py.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
import json, pickle

from .models import Opportunity
from .schemas import OpportunityDetailsResponse


class OpportunityRepository:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        self._opportunities = None
        self._skipped = {}

    def _load(self):
        if self._opportunities is not None: return
        try:
            with (self.data_dir/"prepared"/"opportunities.pkl").open("rb") as f: self._opportunities=pickle.load(f)
            self._skipped=json.loads((self.data_dir/"prepared"/"skipped.json").read_text(encoding="utf-8"))
        except (OSError, ValueError, pickle.PickleError, EOFError): self._opportunities=None; self._skipped={}

    def is_ready(self) -> bool:
        self._load(); return self._opportunities is not None

    def all(self) -> list[Opportunity]:
        self._load(); return list(self._opportunities or [])

    def skipped(self) -> dict[str, str]:
        self._load(); return dict(self._skipped)

    def get(self, opportunity_id: str) -> Opportunity | None:
        self._load(); return next((o for o in self._opportunities or [] if o.opportunity_id==opportunity_id),None)

    def get_details(self, opportunity_id: str, now: datetime) -> OpportunityDetailsResponse | None:
        from .rules.availability import availability
        from .schemas import OpportunityDetailsResponse, EligibilityRequirements
        opp=self.get(opportunity_id)
        if opp is None:return None
        val=lambda key: opp.value(key).isoformat() if hasattr(opp.value(key),"isoformat") else opp.value(key)
        warnings=list(opp.warnings)
        if opp.conflicts: warnings.extend(f"تختلف الإعلانات حول {field}" for field in sorted(opp.conflicts))
        return OpportunityDetailsResponse(evidence_version=','.join(opp.source_ids),opportunity_id=opp.opportunity_id,
            canonical_id=opp.opportunity_id,title=val("title") or "فرصة", opportunity_type=val("opportunity_type"),
            description=opp.announcements[0].content if opp.announcements else None,location=val("city"),delivery_mode=val("delivery_mode"),
            start_date=val("start_date"),end_date=val("end_date"),remote_participation_allowed=val("remote_participation_allowed"),
            physical_attendance_required=val("physical_attendance_required"),duration=val("duration_days"),deadline=val("deadline_date"),
            application_status=availability(opp,now).state,application_url=val("application_url"),required_skills=val("required_skills"),
            cost=val("fee_sar"),source_ids=opp.source_ids,topics=[val("title")] if val("title") else [],
            eligibility_requirements=EligibilityRequirements(mandatory=val("mandatory_requirements"),preferred=val("preferred_requirements")),
            data_warnings=warnings)
