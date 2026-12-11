"""SOC 2 report metadata: report type, period, opinion (pure, best-effort regex extraction)."""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

_MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december"
_DATE = rf"(?:(?:{_MONTHS})\s+\d{{1,2}},?\s+\d{{4}}|\d{{4}}-\d{{2}}-\d{{2}})"
_PERIOD = re.compile(
    rf"(?:period|from)\s+(?:from\s+)?(?P<start>{_DATE})\s+(?:to|through|until|-)\s+(?P<end>{_DATE})",
    re.IGNORECASE,
)
_AS_OF = re.compile(rf"\bas\s+of\s+(?P<date>{_DATE})", re.IGNORECASE)
_TYPE2 = re.compile(r"\btype\s*(?:2|ii)\b", re.IGNORECASE)
_TYPE1 = re.compile(r"\btype\s*(?:1|i)\b", re.IGNORECASE)
_OPINIONS = (
    ("adverse", re.compile(r"\badverse\s+opinion\b", re.IGNORECASE)),
    ("disclaimer", re.compile(r"\bdisclaimer\s+of\s+opinion\b|\bdo\s+not\s+express", re.I)),
    ("qualified", re.compile(r"(?<!un)\bqualified\s+opinion\b|\bexcept\s+for\b", re.IGNORECASE)),
    ("unqualified", re.compile(r"\bunqualified\b|\bunmodified\s+opinion\b", re.IGNORECASE)),
)


def _parse_date(raw: str) -> date | None:
    raw = re.sub(r"\s+", " ", raw.replace(",", "")).strip()
    for fmt in ("%B %d %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None


def extract_report_meta(text: str) -> dict[str, Any]:
    """Look in the first ~20k characters (sections 1-3 hold the opinion and the period)."""
    head = text[:20000]
    meta: dict[str, Any] = {}
    if _TYPE2.search(head):
        meta["report_type"] = "type2"
    elif _TYPE1.search(head):
        meta["report_type"] = "type1"
    if m := _PERIOD.search(head):
        start, end = _parse_date(m.group("start")), _parse_date(m.group("end"))
        if start and end and start <= end:
            meta["period_start"], meta["period_end"] = start.isoformat(), end.isoformat()
    elif (m := _AS_OF.search(head)) and (as_of := _parse_date(m.group("date"))):
        meta["period_end"] = as_of.isoformat()
    for name, pattern in _OPINIONS:
        if pattern.search(head):
            meta["opinion"] = name
            break
    return meta


def default_valid_until(meta: dict[str, Any]) -> date | None:
    """Reports are customarily relied on for 12 months after the period end (then a bridge
    letter or a new report). Used only when the uploader did not set `valid_until`."""
    end = meta.get("period_end")
    if not end:
        return None
    period_end = date.fromisoformat(end)
    try:
        return period_end.replace(year=period_end.year + 1)
    except ValueError:  # 29 February
        return period_end.replace(year=period_end.year + 1, day=28)
