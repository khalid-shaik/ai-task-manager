"""Flow and effort analytics."""
from collections import Counter
from datetime import date, datetime, timedelta
from statistics import median


def _week(d: date) -> date:
    return d - timedelta(days=d.weekday())


def throughput(tasks: list[dict], today: date, weeks: int = 8) -> list[tuple[str, int]]:
    counts = Counter(_week(date.fromisoformat(t["done_at"][:10])) for t in tasks if not t["trashed"] and t["status"] == "done" and t["done_at"] and not t["parent_id"])
    start = _week(today)
    return [((start - timedelta(weeks=w)).strftime("%d %b"), counts.get(start - timedelta(weeks=w), 0)) for w in range(weeks - 1, -1, -1)]


def cycle_times(tasks: list[dict]) -> list[float]:
    out = []
    for t in tasks:
        if not t["trashed"] and t["status"] == "done" and t["done_at"] and not t["parent_id"]:
            days = (datetime.fromisoformat(t["done_at"]) - datetime.fromisoformat(t["created"])).total_seconds() / 86400
            out.append(round(max(0.0, days), 1))
    return out


def cycle_summary(tasks: list[dict]) -> dict | None:
    ct = cycle_times(tasks)
    if not ct:
        return None
    s = sorted(ct)
    return {"median": round(median(s), 1), "p85": round(s[min(len(s) - 1, int(0.85 * len(s)))], 1), "count": len(s)}


def estimate_accuracy(tasks: list[dict], minutes: dict[int, int]) -> float | None:
    """Average tracked / estimated for finished tasks. 1.0 = perfect, above 1 = tasks take longer than planned."""
    r = [minutes[t["id"]] / t["est_min"] for t in tasks if t["status"] == "done" and t["est_min"] and minutes.get(t["id"])]
    return round(sum(r) / len(r), 2) if r else None


def time_by_project(tasks: list[dict], entries: list[dict], projects: list[dict]) -> dict[str, int]:
    pid = {t["id"]: t["project_id"] for t in tasks}
    name = {p["id"]: p["name"] for p in projects}
    out: Counter = Counter()
    for e in entries:
        out[name.get(pid.get(e["task_id"]), "No project")] += e["minutes"] or 0
    return dict(sorted(out.items(), key=lambda x: -x[1]))


def burnup(tasks: list[dict], today: date, weeks: int = 8) -> list[dict]:
    """Cumulative tasks created vs finished per week (leaf tasks only)."""
    parents = {t["parent_id"] for t in tasks if t["parent_id"]}
    leaves = [t for t in tasks if not t["trashed"] and t["id"] not in parents]
    out = []
    for w in range(weeks - 1, -1, -1):
        end = _week(today) - timedelta(weeks=w) + timedelta(days=6)
        out.append({"week": end.strftime("%d %b"),
                    "scope": sum(1 for t in leaves if date.fromisoformat(t["created"][:10]) <= end),
                    "done": sum(1 for t in leaves if t["status"] == "done" and t["done_at"] and date.fromisoformat(t["done_at"][:10]) <= end)})
    return out
