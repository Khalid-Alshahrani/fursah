"""Block: rank candidates by how well they match the topic.

Spec
----
search(text, candidates, top_k) -> list[Candidate]

Input:  the topic text (Arabic, may mix in English such as "Power BI"), the
        candidates that passed the rules, and how many to return.
Output: at most `top_k` candidates, best first, each with `score` set
        (higher is better). Candidates with no real match are left out.

Rules:
- Match on the opportunity's own words (title, description quotes), not on
  the city or type: those are filters, already applied.
- Arabic needs normalizing before matching: أ/إ/آ -> ا, ة -> ه, ى -> ي,
  remove tashkeel and tatweel.
- Any method is fine: keywords (BM25), embeddings, or the model as a reranker.

Check: checks/test_retrieval.py: for sample topics, the expected opportunity
is in your top results.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import replace

from ..models import Candidate


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).lower()
    text = re.sub(r"[\u064b-\u065f\u0670ـ]", "", text)
    return text.translate(str.maketrans({"أ":"ا", "إ":"ا", "آ":"ا", "ة":"ه", "ى":"ي"}))


def search(text: str, candidates: list[Candidate], top_k: int = 10) -> list[Candidate]:
    query = _norm(text).strip()
    if not query or not candidates or top_k <= 0:
        return []
    terms = [t for t in re.findall(r"[\w]+", query) if len(t) > 1]
    ranked = []
    for candidate in candidates:
        opp = candidate.opportunity
        texts = [_norm(str(opp.value("title") or ""))]
        texts.extend(_norm(a.content) for a in opp.announcements)
        corpus = " ".join(texts)
        exact = query in corpus
        hits = sum(1 for term in terms if term in corpus)
        if exact or (terms and hits == len(terms)):
            score = 100.0 if exact else 70.0 + hits / len(terms) * 20
            ranked.append(replace(candidate, score=score))
    ranked.sort(key=lambda c: (-c.score, c.opportunity.opportunity_id))
    return ranked[:top_k]
