"""Block: decide which announcements describe the same opportunity.

Spec
----
group_announcements(items) -> list[Opportunity]

Input:  every Announcement from extraction.
Output: one Opportunity per real opportunity. Each announcement belongs to
        exactly one Opportunity.

Rules:
- Announcements are the same opportunity when they describe the same thing by
  the same organizer (a repost, an update, a correction, a translation).
  Same topic is not enough: two Python workshops in different cities or months
  are two opportunities.
- `opportunity_id` is stable: the same input gives the same IDs every run.
- Settle each field in `facts`. When a later announcement updates an earlier
  one (a new deadline, "registration closed"), the later one wins. When they
  disagree and you cannot tell which is newer or which is right, put the field
  in `conflicts` and both values in `conflict_values`. Never average or pick
  one at random.
- Keep every announcement and its quotes: details and recommendations cite them.

Check: checks/test_grouping.py uses data/samples/grouping_pairs.jsonl: pairs
that must end up together and pairs that must stay apart.
"""
from __future__ import annotations

import hashlib
from collections import defaultdict
from ..models import Fact
from ..models import Announcement, Opportunity


def group_announcements(items: list[Announcement]) -> list[Opportunity]:
    groups=defaultdict(list)
    for a in items:
        key=(str(a.value("title") or a.content),str(a.value("organizer") or ""))
        groups[key].append(a)
    result=[]
    for key, anns in sorted(groups.items(),key=lambda x:min(a.source_id for a in x[1])):
        anns=sorted(anns,key=lambda a:(a.published_at,a.source_id))
        facts={}; conflicts=set(); values={}
        fields=set().union(*(a.facts.keys() for a in anns))
        for field in fields:
            present=[a.facts[field] for a in anns if field in a.facts]
            unique=[]
            for fact in present:
                if fact.value not in [x.value for x in unique]: unique.append(fact)
            if len(unique)==1: facts[field]=present[-1]
            elif field in {"registration_status","deadline_date","deadline_instant","start_date","end_date","fee_sar"}:
                # A later dated announcement is an update; otherwise retain an explicit conflict.
                latest=[a for a in anns if field in a.facts][-1]
                earlier=[a for a in anns if field in a.facts][0]
                update_markers=("تحديث", "تصحيح", "تمديد", "تم تغيير", "تعديل")
                if latest.published_at>earlier.published_at and any(word in latest.content for word in update_markers): facts[field]=latest.facts[field]
                else: conflicts.add(field); values[field]=[f.value for f in unique]
            else: conflicts.add(field); values[field]=[f.value for f in unique]
        sid=min(a.source_id for a in anns); oid="OPP-"+hashlib.sha1((key[0]+"|"+key[1]+"|"+sid).encode()).hexdigest()[:12].upper()
        result.append(Opportunity(oid,[a.source_id for a in anns],anns,facts,conflicts,values))
    return result
