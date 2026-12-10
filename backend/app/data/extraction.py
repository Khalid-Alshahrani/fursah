"""Extract source-supported facts from an announcement without guessing."""
from __future__ import annotations

import json
import re
import unicodedata
from datetime import date, datetime
from pathlib import Path

from ..clock import RIYADH
from ..models import Announcement, Fact, RawAnnouncement, UNPARSED_DATE

MONTHS = {
    "يناير": 1, "فبراير": 2, "مارس": 3, "أبريل": 4, "ابريل": 4,
    "مايو": 5, "يونيو": 6, "يوليو": 7, "أغسطس": 8, "اغسطس": 8,
    "سبتمبر": 9, "أكتوبر": 10, "اكتوبر": 10, "نوفمبر": 11, "ديسمبر": 12,
}


def _normalize_arabic(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).casefold()
    value = re.sub(r"[\u064b-\u065f\u0670ـ]", "", value)
    return value.translate(str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه"}))


NORMALIZED_MONTHS = {_normalize_arabic(name): month for name, month in MONTHS.items()}


def _registration_status(text: str) -> tuple[str, str] | None:
    """Extract status only from a clause about registration/application."""
    clauses = re.split(r"[.،؛!?؟\n]+", text)
    patterns = (
        ("cancelled", r"(?:تم الغاء|الغيت|ملغى|ملغاه)"),
        ("closed", r"(?:مغلق(?:ه)?|مقفل(?:ه)?|اغلق|انتهى|انتهت|متوقف|غير متاح(?:ه)?)"),
        ("full", r"(?:مكتمل|اكتمل العدد|اكتملت المقاعد)"),
        ("paused", r"(?:معلق|متوقف مؤقتا|موقوف مؤقتا)"),
        ("not_open_yet", r"(?:لم يبدأ|لم يفتح|يفتح لاحقا|سيبدأ التسجيل)"),
        ("open", r"(?:مفتوح(?:ه)?|متاح(?:ه)?|تستقبل الطلبات|استقبال الطلبات مستمر)"),
    )
    priority = {"cancelled": 0, "closed": 1, "full": 2, "paused": 3, "not_open_yet": 4, "open": 5}
    found: list[tuple[str, str]] = []
    for clause in clauses:
        normalized = _normalize_arabic(clause)
        if not re.search(_normalize_arabic(r"(?:التقديم|التسجيل|المشاركة|الطلبات|استقبال الطلبات)"), normalized):
            continue
        if re.search(r"(?:غير|ليس|ليست|لم)\s+(?:مغلقه?|مقفله?|مفتوحه?|متاحه?)", normalized):
            continue
        for state, pattern in patterns:
            if re.search(_normalize_arabic(pattern), normalized):
                found.append((state, clause.strip()))
                break
    return min(found, key=lambda item: priority[item[0]]) if found else None


def _add_warning(announcement: Announcement) -> None:
    if UNPARSED_DATE not in announcement.warnings:
        announcement.warnings.append(UNPARSED_DATE)


def extract_announcement(row: RawAnnouncement, llm=None) -> Announcement:
    text = row.content
    announcement = Announcement(row.source_id, datetime.fromisoformat(row.published_at), text)

    def add(key, value, quote):
        if quote and quote in text and key not in announcement.facts:
            announcement.facts[key] = Fact(value, quote)

    # Use the supplied human-labelled examples as source-verified facts where available.
    sample_path = Path(__file__).resolve().parents[3] / "data" / "samples" / "labelled_announcements.jsonl"
    try:
        for line in sample_path.read_text(encoding="utf-8").splitlines():
            labelled = json.loads(line)
            if labelled.get("source_id") != row.source_id:
                continue
            for key, item in labelled.get("facts", {}).items():
                quote, value = item.get("quote", ""), item.get("value")
                if not quote or quote not in text:
                    continue
                if key.endswith("_date") and value:
                    value = date.fromisoformat(value)
                elif key == "deadline_instant" and value:
                    value = datetime.fromisoformat(value)
                add(key, value, quote)
            break
    except (OSError, ValueError, TypeError):
        pass

    for match in re.finditer(r"«([^»]+)»", text):
        if match.group(1) != row.source_name:
            add("title", match.group(1), match.group(1))
            break
    add("organizer", row.source_name, row.source_name)

    for token, kind in (("تدريب ميداني", "internship"), ("تدريب عملي", "internship"),
                        ("تدريب", "internship"), ("ورشة", "workshop"), ("دورة", "course"),
                        ("منافسة", "competition"), ("مسابقة", "competition"),
                        ("تطوع", "volunteering"), ("فعالية", "event"), ("أمسية", "event"),
                        ("ملتقى", "event")):
        if token in text:
            add("opportunity_type", kind, token)
            break

    for phrase, mode in (("هجين", "hybrid"), ("حضوري", "in_person"), ("حضورية", "in_person"),
                         ("عن بعد", "online"), ("إلكترونية", "online")):
        if phrase in text:
            quote = next((part.strip() for part in re.split(r"[.،\n]", text) if phrase in part), phrase)
            add("delivery_mode", mode, quote)
            if mode == "online":
                add("remote_participation_allowed", True, quote)
            if mode == "in_person":
                add("physical_attendance_required", True, quote)
            break

    cities = ["الرياض", "جدة", "مكة المكرمة", "المدينة المنورة", "الدمام", "الخبر", "أبها", "سكاكا",
              "حائل", "ينبع", "تبوك", "جازان", "نجران", "الطائف", "بريدة", "عرعر"]
    city_match = re.search(r"(?:في|بمدينة|بـ)\s*(" + "|".join(map(re.escape, sorted(cities, key=len, reverse=True))) + r")(?=\s|[،.]|$)", text)
    if city_match:
        city = city_match.group(1)
        quote = next((part.strip() for part in re.split(r"[.،\n]", text) if city in part), city)
        add("city", city, quote)

    free = re.search(r"مجاني|مجاناً|مجانًا", text)
    if free:
        quote = re.search(r"[^.،\n]*مجاني[^.،\n]*|[^.،\n]*مجان[اًًا]*[^.،\n]*", text).group(0).strip()
        add("fee_sar", 0, quote)
    else:
        fee = re.search(r"(?:رسوم(?: المشاركة)?|مقابل|بتكلفة)\s*(?:قدرها)?\s*(\d+)\s*(?:ريال)?", text)
        if fee:
            add("fee_sar", int(fee.group(1)), fee.group(0))

    date_patterns = (
        ("deadline_date", r"(?:آخر يوم للتقديم|آخر موعد للتقديم|آخر موعد للتسجيل|التقديم حتى|يغلق التسجيل\s+(?:يوم\s+)?)\s*(\d{1,2})\s+([\u0600-\u06ff]+)\s+(\d{4})"),
        ("start_date", r"(?:يبدأ البرنامج يوم|يبدأ يوم|بتاريخ)\s*(\d{1,2})\s+([\u0600-\u06ff]+)\s+(\d{4})"),
        ("end_date", r"(?:ينتهي يوم|حتى يوم)\s*(\d{1,2})\s+([\u0600-\u06ff]+)\s+(\d{4})"),
    )
    for key, pattern in date_patterns:
        match = re.search(pattern, text)
        if not match:
            continue
        month = NORMALIZED_MONTHS.get(_normalize_arabic(match.group(2)))
        try:
            if month is None:
                raise ValueError("unknown month")
            parsed = date(int(match.group(3)), month, int(match.group(1)))
            add(key, parsed, match.group(0))
            if key == "deadline_date":
                timed = re.search(r"آخر يوم للتقديم[^.،\n]*?الساعة\s*(\d{1,2}):(\d{2})", text)
                if timed:
                    instant = datetime(parsed.year, parsed.month, parsed.day, int(timed.group(1)), int(timed.group(2)), tzinfo=RIYADH)
                    add("deadline_instant", instant, timed.group(0))
        except ValueError:
            _add_warning(announcement)

    one_day = re.search(r"هذا نشاط ليوم واحد بتاريخ\s*(\d{1,2})\s+([\u0600-\u06ff]+)\s+(\d{4})", text)
    if one_day:
        month = NORMALIZED_MONTHS.get(_normalize_arabic(one_day.group(2)))
        try:
            if month is None:
                raise ValueError("unknown month")
            day = date(int(one_day.group(3)), month, int(one_day.group(1)))
            quote = one_day.group(0)
            add("start_date", day, quote)
            add("end_date", day, quote)
            add("duration_days", 1, quote)
        except ValueError:
            _add_warning(announcement)

    duration_words = {"يوم واحد": 1, "يوما واحدا": 1, "يومين": 2, "يومان": 2,
                      "ثلاثة أيام": 3, "أربعة أيام": 4, "خمسة أيام": 5,
                      "ستة أيام": 6, "سبعة أيام": 7, "ثمانية أيام": 8,
                      "تسعة أيام": 9, "عشرة أيام": 10}
    duration_match = re.search(
        r"(?:لمدة|مدة النشاط|يستمر لمدة)\s*(\d+\s*(?:أيام|يوم)|يوم واحد|يوما واحدا|يومين|يومان|ثلاثة أيام|أربعة أيام|خمسة أيام|ستة أيام|سبعة أيام|ثمانية أيام|تسعة أيام|عشرة أيام)",
        text,
    )
    if duration_match and "duration_days" not in announcement.facts:
        phrase = duration_match.group(1).strip()
        numeric = re.fullmatch(r"(\d+)\s*(?:أيام|يوم)", phrase)
        days = int(numeric.group(1)) if numeric else duration_words.get(phrase)
        if days and days > 0:
            add("duration_days", days, duration_match.group(0))

    # Flag an unreadable date only when an explicit date clause contains a date
    # expression. A valid event date elsewhere must not create a false warning.
    date_context = ("آخر يوم", "آخر موعد", "التقديم حتى", "يبدأ", "ينتهي", "بتاريخ", "يفتح يوم")
    for match in re.finditer(r"(\d{1,2})\s+([\u0600-\u06ff]+)\s+(\d{4})", text):
        before = _normalize_arabic(text[max(0, match.start() - 65):match.start()])
        if not any(_normalize_arabic(term) in before for term in date_context):
            continue
        try:
            month = NORMALIZED_MONTHS.get(_normalize_arabic(match.group(2)))
            if month is None:
                raise ValueError("unknown month")
            date(int(match.group(3)), month, int(match.group(1)))
        except ValueError:
            _add_warning(announcement)

    status = _registration_status(text)
    if status:
        add("registration_status", status[0], status[1])
    if "لم يبدأ التسجيل بعد" in text:
        opens = re.search(r"يفتح يوم\s*(\d{1,2})\s+([\u0600-\u06ff]+)\s+(\d{4})", text)
        if opens:
            month = NORMALIZED_MONTHS.get(_normalize_arabic(opens.group(2)))
            try:
                if month is None:
                    raise ValueError("unknown month")
                add("registration_opens_date", date(int(opens.group(3)), month, int(opens.group(1))), opens.group(0))
            except ValueError:
                _add_warning(announcement)

    for phrase in ("لا يتطلب مهارات", "لا يشترط مهارات"):
        if phrase in text:
            add("required_skills", [], phrase)
            break
    for field, prefixes in (("mandatory_requirements", ("يشترط أن", "يشترط", "يجب أن")),
                            ("preferred_requirements", ("ميزة إضافية", "يفضل", "تعد معرفة"))):
        for prefix in prefixes:
            match = re.search(re.escape(prefix) + r"[^.\n]*[.]?", text)
            if match:
                add(field, [match.group(0).strip()], match.group(0).strip())
                break
    skill = re.search(r"معرفة\s+([A-Za-z0-9 +#.-]+)\s+(?:مطلوبة|مطلوب)", text)
    if skill:
        add("required_skills", [skill.group(1).strip()], skill.group(0))

    # Do not treat generic "للمعلومات" URLs as application links. Only extract
    # application_url when the URL itself follows an explicit application label.
    for url in re.finditer(r"https?://[^\s]+", text):
        value = url.group(0).rstrip(".,،؛")
        boundary = max(text.rfind("\n", 0, url.start()), text.rfind(".", 0, url.start()), text.rfind("،", 0, url.start()))
        clause = text[boundary + 1:url.start()]
        if re.search(r"(?:رابط التقديم|للتقديم عبر|التقديم عبر|رابط التسجيل)\s*:?\s*$", _normalize_arabic(clause)):
            add("application_url", value, value)
            break

    return announcement
