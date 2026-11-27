"""Quick capture: 'Send invoices every month +Admin #money p1 30m tomorrow'."""
import re
from datetime import date, timedelta

from .recur import parse_phrase

WEEKDAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
_WD = r"(?:mon(?:day)?|tue(?:s|sday)?|wed(?:nesday)?|thu(?:r|rs|rsday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)"
_MON = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_LEAD = r"(?:\b(?:by|on|due|before|until)\s+)?"


def _d(y, m, d):
    try:
        return date(y, m, d)
    except ValueError:
        return None


def _next_wd(today: date, wd: int) -> date:
    return today + timedelta(days=((wd - today.weekday()) % 7) or 7)


def _year(day, month, today):
    d = _d(today.year, month, day)
    return _d(today.year + 1, month, day) if d and d < today else d


def parse_due(s: str, today: date) -> tuple[date | None, str]:
    low = s.lower()
    rules = [
        (rf"{_LEAD}\b(\d{{4}})-(\d{{2}})-(\d{{2}})\b", lambda m: _d(int(m[1]), int(m[2]), int(m[3]))),
        (rf"{_LEAD}\bday after tomorrow\b", lambda m: today + timedelta(days=2)),
        (rf"{_LEAD}\b(?:tomorrow|tmrw|tmr)\b", lambda m: today + timedelta(days=1)),
        (rf"{_LEAD}\b(?:today|tonight|eod)\b", lambda m: today),
        (r"\bin\s+(\d+)\s+(day|days|week|weeks)\b", lambda m: today + timedelta(days=int(m[1]) * (7 if m[2].startswith("week") else 1))),
        (rf"{_LEAD}\bnext week\b", lambda m: _next_wd(today, 0)),
        (rf"{_LEAD}\b(?:next\s+|this\s+)?({_WD})\b", lambda m: _next_wd(today, WEEKDAYS[m[1][:3]])),
        (rf"{_LEAD}\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MON})\b", lambda m: _year(int(m[1]), MONTHS[m[2][:3]], today)),
        (rf"{_LEAD}\b({_MON})\s+(\d{{1,2}})(?:st|nd|rd|th)?\b", lambda m: _year(int(m[2]), MONTHS[m[1][:3]], today)),
        (rf"{_LEAD}\b(\d{{1,2}})/(\d{{1,2}})\b", lambda m: _year(int(m[1]), int(m[2]), today)),
    ]
    for pat, fn in rules:
        m = re.search(pat, low)
        if m:
            d = fn(m)
            if d:
                return d, s[:m.start()] + " " + s[m.end():]
    return None, s


def _cut(s, m):
    return s[:m.start()] + " " + s[m.end():]


def parse_quick_add(text: str, today: date | None = None) -> dict:
    today = today or date.today()
    original = (text or "").strip()
    s = f" {original} "
    out = {"title": "", "project": "", "tags": [], "priority": 2, "est_min": None, "due": None, "recur": None}

    m = re.search(r'(?<!\S)\+("([^"]+)"|[\w-]+)', s)
    if m:
        out["project"] = (m.group(2) or m.group(1)).strip()
        s = _cut(s, m)
    for m in list(re.finditer(r"(?<!\S)#([A-Za-z][\w-]*)", s)):
        out["tags"].append(m.group(1).lower())
    s = re.sub(r"(?<!\S)#[A-Za-z][\w-]*", " ", s)

    m = re.search(r"(?<!\S)(p[123]|!high|!med|!low|!!!)(?!\S)", s, re.I)
    if m:
        out["priority"] = {"p1": 1, "!high": 1, "!!!": 1, "p2": 2, "!med": 2, "p3": 3, "!low": 3}[m.group(1).lower()]
        s = _cut(s, m)
    else:
        m = re.search(r"\burgent\b", s, re.I)
        if m:
            out["priority"] = 1
            s = _cut(s, m)

    out["recur"], s = parse_phrase(s)

    m = re.search(r"(?:\bfor\s+)?(?<![\w.:])(\d+(?:\.\d+)?)\s*(?:hours?|hrs?|h)(?![a-z])(?:\s*(\d+)\s*(?:minutes?|mins?|m)(?![a-z]))?", s, re.I)
    if m:
        out["est_min"] = round(float(m.group(1)) * 60 + (int(m.group(2)) if m.group(2) else 0))
        s = _cut(s, m)
    else:
        m = re.search(r"(?:\bfor\s+)?(?<![\w.:])(\d+)\s*(?:minutes?|mins?|m)(?![a-z])", s, re.I)
        if m:
            out["est_min"] = int(m.group(1))
            s = _cut(s, m)

    out["due"], s = parse_due(s, today)
    title = re.sub(r"\s+", " ", s).strip(" -,:;.")
    title = re.sub(r"(?:\s+(?:by|on|for|due|before|until|at|every))+$", "", title, flags=re.I).strip(" -,:;.")
    out["title"] = title or original
    out["tags"] = list(dict.fromkeys(out["tags"]))
    return out
