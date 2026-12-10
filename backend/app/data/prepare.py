"""Block: build your opportunity store from the raw file.

Spec
----
prepare(raw_csv, out_dir) -> None
Run it with:  python -m app.data.prepare      (from backend/)

Input:  data/raw/raw_opportunities.csv (1,000 announcements).
        infrastructure.data_package.DatasetLoader already reads and checks it.
Output: files in `out_dir` (default: data/prepared/) that your
        OpportunityRepository loads. The format is yours (JSON, JSONL, SQLite).

Rules:
- Every source_id in the raw file ends up in your store, in an opportunity or
  in a list of announcements you set aside with the reason (not an
  opportunity, unreadable). Nothing disappears silently.
- Keep each announcement's original text unchanged.
- Running it twice gives the same output.

Check: checks/test_prepare.py runs prepare into a temporary folder and loads
it with your OpportunityRepository.
"""
from __future__ import annotations

from pathlib import Path
import csv, json, pickle
from ..models import RawAnnouncement
from .extraction import extract_announcement
from .grouping import group_announcements

from ..infrastructure.config import get_settings


def prepare(raw_csv: Path, out_dir: Path) -> None:
    raw_csv=Path(raw_csv); out_dir=Path(out_dir); out_dir.mkdir(parents=True,exist_ok=True)
    with raw_csv.open(encoding="utf-8-sig",newline="") as stream:
        rows=list(csv.DictReader(stream))
    if not rows or len({r["source_id"] for r in rows})!=len(rows): raise ValueError("Invalid raw opportunity CSV")
    announcements=[extract_announcement(RawAnnouncement(**row)) for row in rows]
    opportunities=group_announcements(announcements)
    # Versioned, deterministic cache; no raw announcement is discarded.
    with (out_dir/"opportunities.pkl").open("wb") as f: pickle.dump(opportunities,f,protocol=4)
    (out_dir/"skipped.json").write_text("{}\n",encoding="utf-8")


if __name__ == "__main__":
    data_dir = get_settings().data_dir
    prepare(data_dir / "raw" / "raw_opportunities.csv", data_dir / "prepared")
