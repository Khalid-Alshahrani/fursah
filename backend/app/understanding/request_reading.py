"""Block: read the user's Arabic request into filters, using the model.

Spec
----
read_request(query, profile, constraints, llm, resolution=None) -> SearchFilters

Input:  the free-text Arabic `query`, the UserProfile and the form's
        SearchConstraints (schemas.py); `llm` is your ModelClient (or anything
        with the same `complete(messages, response_schema) -> dict`).
        `resolution` is DiscoveryRequest.constraint_resolution: after a
        conflict, the user chose "query" or "profile" (the form).
Output: SearchFilters that merge what the query says with what the form says.

Rules:
- Ask the model for a JSON object that matches a schema you write (topic,
  types, cities, modes, dates, budget, duration). Check its answer: a missing
  key, a wrong type or a city outside data/profile-options.json raises
  InvalidModelOutputError (infrastructure/errors.py). Never pass unchecked
  model output on. Name each schema property with plain English words
  (topic, types, cities, modes, budget, duration, date from, date to): the
  fake model in the check finds your properties by those words. A value the
  query does not state is null.
- The form is the user's explicit choice: a form value the query does not
  contradict is kept.
- The query and the form contradict each other (the query says Riyadh, the form
  says Jeddah) -> put the field name in `conflicts` unless `resolution` says
  which side wins. Use the SearchFilters field names (models.py): cities,
  opportunity_types, delivery_modes, max_budget_sar, max_duration_days,
  available_from, available_to. After resolution
  "query" the query's value is used; after "profile" the form's value is.
- The model reads the text; it does not decide eligibility or availability.
- `readable` lists the filters in plain words, for the reply's
  interpreted_filters.

Example:
  query «ورشة بايثون حضورية في جدة»  form: location_preference None
  -> topic "بايثون", opportunity_types ["workshop"], delivery_modes
     ["in_person"], cities ["جدة"], conflicts [].

Check: checks/test_request_reading.py runs against a fake model with canned
answers, so it needs no key.
"""
from __future__ import annotations

from ..models import SearchFilters
from ..schemas import SearchConstraints, UserProfile
import re
from ..infrastructure.data_package import load_profile_catalog
from pathlib import Path
from ..infrastructure.errors import InvalidModelOutputError


def read_request(query: str, profile: UserProfile, constraints: SearchConstraints, llm,
                 resolution: str | None = None) -> SearchFilters:
    schema = {"type":"object", "properties": {
        "topic":{"type":"string"}, "types":{"type":"array","items":{"type":"string"}},
        "cities":{"type":"array","items":{"type":"string"}}, "modes":{"type":"array","items":{"type":"string"}},
        "date_from":{"type":["string","null"]}, "date_to":{"type":["string","null"]},
        "budget":{"type":["number","null"]}, "duration":{"type":["integer","null"]}},
        "required":["topic","types","cities","modes","date_from","date_to","budget","duration"], "additionalProperties":False}
    data = llm.complete([{"role":"system","content":"اقرأ الطلب واستخرج فقط القيود المذكورة صراحة. لا تخمن. أعد JSON."},
                         {"role":"user","content":query}], schema)
    try:
        if not isinstance(data, dict) or any(k not in data for k in schema["required"]): raise ValueError()
        for key in ("types","cities","modes"):
            if not isinstance(data[key], list) or any(not isinstance(x,str) for x in data[key]): raise ValueError()
        if not isinstance(data["topic"],str): raise ValueError()
        catalog = load_profile_catalog(Path(__file__).resolve().parents[3] / "data")
        if any(city not in catalog["CITIES"] for city in data["cities"]): raise ValueError()
        from datetime import date
        query_values = {"cities":data["cities"], "opportunity_types":data["types"], "delivery_modes":data["modes"],
            "max_budget_sar":data["budget"], "max_duration_days":data["duration"],
            "available_from":date.fromisoformat(data["date_from"]) if data["date_from"] else None,
            "available_to":date.fromisoformat(data["date_to"]) if data["date_to"] else None}
    except Exception as exc: raise InvalidModelOutputError("Invalid request interpretation") from exc
    form_values = {"cities":constraints.location_preference or [], "opportunity_types":constraints.opportunity_types,
        "delivery_modes":constraints.delivery_modes, "max_budget_sar":constraints.max_budget_sar,
        "max_duration_days":constraints.max_duration_days, "available_from":constraints.available_from,
        "available_to":constraints.available_to}
    filters = SearchFilters(topic=data["topic"] or query.strip())
    conflicts=[]
    for field, qval in query_values.items():
        fval=form_values[field]
        qset=bool(qval) if isinstance(qval,list) else qval is not None
        fset=bool(fval) if isinstance(fval,list) else fval is not None
        mismatch = qset and fset and qval != fval
        if mismatch and resolution is None: conflicts.append(field)
        chosen = qval if (resolution == "query" or not fset) else fval
        if mismatch and resolution is None: chosen=qval
        setattr(filters, field, chosen or ([] if field in ("cities","opportunity_types","delivery_modes") else None))
    filters.conflicts=conflicts
    for field in ("cities","opportunity_types","delivery_modes","max_budget_sar","max_duration_days","available_from","available_to"):
        value=getattr(filters,field)
        if value is not None and value != []: filters.readable.append(f"{field}: {', '.join(map(str,value)) if isinstance(value,list) else value}")
    return filters


def fallback_read_request(query: str, profile: UserProfile, constraints: SearchConstraints,
                          data_dir: Path, resolution: str | None = None) -> SearchFilters:
    """Extract a conservative topic and common explicit filters without an LLM."""
    del profile  # Never infer request filters from profile values.
    catalog = load_profile_catalog(data_dir)
    query_cities = [city for city in catalog["CITIES"] if city and city in query]
    has_remote = bool(re.search(r"عن\s+بعد|اونلاين|online", query, re.IGNORECASE))
    has_in_person = bool(re.search(r"حضوري|حضورية|حضوريّاً|in_person", query, re.IGNORECASE))
    remote_and_city_or = has_remote and bool(query_cities) and bool(re.search(r"أو|او|\bor\b", query, re.IGNORECASE))
    query_modes = []
    if has_in_person:
        query_modes.append("in_person")
    if has_remote and not remote_and_city_or:
        query_modes.append("online")

    type_terms = (("ورشة", "workshop"), ("دورة", "course"), ("تدريب", "internship"),
                  ("تطوع", "volunteering"), ("مسابقة", "competition"), ("منافسة", "competition"),
                  ("فعالية", "event"), ("ملتقى", "event"))
    query_types = list(dict.fromkeys(kind for term, kind in type_terms if term in query))

    topic = query
    for city in sorted(query_cities, key=len, reverse=True):
        topic = re.sub(r"(?:في|بمدينة|بـ)\s*" + re.escape(city), " ", topic)
        topic = topic.replace(city, " ")
    topic = re.sub(r"عن\s+بعد|حضوري(?:ة)?|حضوريّاً|اونلاين|online|in_person", " ", topic, flags=re.IGNORECASE)
    topic = re.sub(r"أبحث\s+عن|ابحث\s+عن|أرغب\s+في|ارغب\s+في|أريد|اريد|فرص(?:ة)?|أنشطة|نشاط", " ", topic)
    for term, _kind in type_terms:
        topic = topic.replace(term, " ")
    topic = re.sub(r"(?<!\w)(?:أو|او|و)(?!\w)", " ", topic)
    topic = re.sub(r"[،,؟?.!؛:]+", " ", topic)
    topic = " ".join(topic.split()).strip()
    topic = topic or query.strip()

    query_values = {"cities": query_cities, "opportunity_types": query_types,
                    "delivery_modes": query_modes}
    form_values = {"cities": constraints.location_preference or [],
                   "opportunity_types": constraints.opportunity_types,
                   "delivery_modes": constraints.delivery_modes}
    filters = SearchFilters(topic=topic, available_from=constraints.available_from,
        available_to=constraints.available_to, max_budget_sar=constraints.max_budget_sar,
        max_duration_days=constraints.max_duration_days, readable=[f"موضوع البحث: {topic}"])
    conflicts = []
    for field, qvalue in query_values.items():
        form_value = form_values[field]
        mismatch = bool(qvalue and form_value and not set(qvalue).intersection(form_value))
        if mismatch and resolution is None:
            conflicts.append(field)
        if mismatch and resolution == "profile":
            chosen = form_value
        else:
            chosen = qvalue or form_value
        if field == "cities": filters.cities = list(chosen)
        elif field == "opportunity_types": filters.opportunity_types = list(chosen)
        else: filters.delivery_modes = list(chosen)
    filters.conflicts = conflicts
    if filters.cities: filters.readable.append(f"المدينة: {', '.join(filters.cities)}")
    if filters.opportunity_types: filters.readable.append(f"النوع: {', '.join(filters.opportunity_types)}")
    if filters.delivery_modes: filters.readable.append(f"طريقة المشاركة: {', '.join(filters.delivery_modes)}")
    return filters
