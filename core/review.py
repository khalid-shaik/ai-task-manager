"""Weekly review: what needs attention right now."""
from datetime import date, datetime, timedelta

from . import logic


def _days_since(iso: str, today: date) -> int:
    return (today - datetime.fromisoformat(iso).date()).days


def weekly_review(tasks: list[dict], projects: list[dict], entries: list[dict], today: date, stale_days: int = 14, waiting_days: int = 7) -> dict:
    live = [t for t in tasks if not t["trashed"]]
    idx = logic.by_id(tasks)
    open_t = [t for t in live if t["status"] != "done"]
    inbox = logic.smart_list("inbox", tasks, today)
    overdue = logic.smart_list("overdue", tasks, today)
    stale = [t for t in open_t if t["status"] in ("todo", "doing") and not t["parent_id"] and _days_since(t["updated"], today) >= stale_days and not logic.is_deferred(t, today)]
    waiting_old = [t for t in open_t if t["status"] == "waiting" and _days_since(t["updated"], today) >= waiting_days]
    no_next, finished = [], []
    for p in projects:
        pt = [t for t in live if t["project_id"] == p["id"]]
        prog = logic.project_progress(pt)
        if prog["total"] and not prog["open"]:
            finished.append(p)
        elif prog["open"] and logic.next_action(pt, today, idx) is None:
            no_next.append(p)
        elif not prog["total"]:
            no_next.append(p)
    done_week = [t for t in live if t["status"] == "done" and t["done_at"] and _days_since(t["done_at"], today) < 7]
    minutes = sum(e["minutes"] or 0 for e in entries if (today - date.fromisoformat(e["start"][:10])).days < 7)
    tips = []
    if inbox:
        tips.append(f"Process your inbox: {len(inbox)} item(s) need a project, a date or a decision.")
    if overdue:
        tips.append(f"{len(overdue)} task(s) are overdue. Do them, reschedule them or drop them.")
    if stale:
        tips.append(f"{len(stale)} task(s) have not been touched for {stale_days}+ days. Are they still worth doing?")
    if waiting_old:
        tips.append(f"Follow up on {len(waiting_old)} task(s) you have been waiting on for {waiting_days}+ days.")
    if no_next:
        tips.append(f"{len(no_next)} project(s) have no available next action: " + ", ".join(p["name"] for p in no_next[:3]) + ".")
    if finished:
        tips.append(f"{len(finished)} project(s) look finished: " + ", ".join(p["name"] for p in finished[:3]) + ". Archive them?")
    if not tips:
        tips.append("Everything is under control. Plan next week's top three.")
    return {"inbox": inbox, "overdue": overdue, "stale": stale, "waiting_old": waiting_old, "no_next": no_next, "finished": finished,
            "done_week": done_week, "minutes_week": minutes, "tips": tips}
