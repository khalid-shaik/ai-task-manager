"""Recurring task rules. Canonical forms:
daily | weekdays | weekly | weekly:mon,wed | monthly | yearly | every:N:d|w|m   (prefix 'after:' = count from the completion date)."""
import calendar
import re
from datetime import date, timedelta

WD = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def _add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def normalize(rule: str) -> str | None:
    r = (rule or "").strip().lower()
    after = r.startswith("after:")
    body = r[6:] if after else r
    if body in ("daily", "weekdays", "weekly", "monthly", "yearly"):
        ok = body
    elif re.fullmatch(r"weekly:(mon|tue|wed|thu|fri|sat|sun)(,(mon|tue|wed|thu|fri|sat|sun))*", body):
        ok = "weekly:" + ",".join(sorted(set(body[7:].split(",")), key=WD.index))
    elif re.fullmatch(r"every:\d{1,3}:[dwm]", body) and int(body.split(":")[1]) >= 1:
        ok = body
    else:
        return None
    return ("after:" if after else "") + ok


_WDN = r"(?:mon(?:day)?|tue(?:s|sday)?|wed(?:nesday)?|thu(?:r|rs|rsday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)"


def _weekly_rule(listing: str) -> str:
    days = {m.group(0)[:3].lower() for m in re.finditer(_WDN, listing, re.I)}
    return "weekly:" + ",".join(sorted(days, key=WD.index))


def parse_phrase(text: str) -> tuple[str | None, str]:
    """Find a recurrence phrase in free text. Returns (rule, text_without_phrase)."""
    pats = [
        (r"\bevery(!)?\s+(\d{1,3})\s*(day|week|month|year)s?\b", lambda m: f"{'after:' if m[1] else ''}every:{int(m[2]) * (12 if m[3] == 'year' else 1)}:{'m' if m[3] in ('month', 'year') else m[3][0]}"),
        (r"\bevery\s+week\s*days?\b|\bevery\s+weekday\b|\bweekdays\b", lambda m: "weekdays"),
        (rf"\bevery\s+({_WDN}(?:\s*(?:,|and|&)\s*{_WDN})*)\b", lambda m: _weekly_rule(m[1])),
        (r"\b(every\s+day|daily|everyday)\b", lambda m: "daily"),
        (r"\b(every\s+week|weekly)\b", lambda m: "weekly"),
        (r"\b(every\s+month|monthly)\b", lambda m: "monthly"),
        (r"\b(every\s+year|yearly|annually)\b", lambda m: "yearly"),
    ]
    for pat, fn in pats:
        m = re.search(pat, text, re.I)
        if m:
            return normalize(fn(m)), (text[:m.start()] + " " + text[m.end():])
    return None, text


def describe(rule: str | None) -> str:
    r = normalize(rule or "")
    if not r:
        return ""
    after = r.startswith("after:")
    body = r[6:] if after else r
    if body.startswith("every:"):
        _, n, u = body.split(":")
        text = f"every {n} {'day' if u == 'd' else 'week' if u == 'w' else 'month'}{'s' if int(n) > 1 else ''}"
    elif body.startswith("weekly:"):
        text = "every " + ", ".join(w.capitalize() for w in body[7:].split(","))
    else:
        text = {"daily": "every day", "weekdays": "every weekday", "weekly": "every week", "monthly": "every month", "yearly": "every year"}[body]
    return text + (" (after completion)" if after else "")


def next_due(rule: str, due: date | None, completed: date) -> date:
    """Next occurrence strictly after the completion date (so a late task never piles up overdue copies)."""
    r = normalize(rule)
    if not r:
        raise ValueError(f"Bad recurrence rule: {rule!r}")
    after = r.startswith("after:")
    body = r[6:] if after else r
    base = completed if (after or due is None) else due
    step = _stepper(body)
    nxt = step(base)
    while nxt <= completed:
        nxt = step(nxt)
    return nxt


def _stepper(body: str):
    if body == "daily":
        return lambda d: d + timedelta(days=1)
    if body == "weekdays":
        return lambda d: d + timedelta(days=3 if d.weekday() == 4 else 2 if d.weekday() == 5 else 1)
    if body == "weekly":
        return lambda d: d + timedelta(days=7)
    if body == "monthly":
        return lambda d: _add_months(d, 1)
    if body == "yearly":
        return lambda d: _add_months(d, 12)
    if body.startswith("weekly:"):
        days = sorted(WD.index(w) for w in body[7:].split(","))

        def step(d):
            for i in range(1, 8):
                if (d + timedelta(days=i)).weekday() in days:
                    return d + timedelta(days=i)
        return step
    _, n, u = body.split(":")
    n = int(n)
    return (lambda d: d + timedelta(days=n)) if u == "d" else (lambda d: d + timedelta(days=7 * n)) if u == "w" else (lambda d: _add_months(d, n))
