"""Smart lists, blocking, scoring, project progress and board moves."""
from datetime import date, timedelta

from .store import _ids

BOARD = ["todo", "doing", "waiting", "done"]
PRIORITY_NAME = {1: "High", 2: "Medium", 3: "Low"}


def _due(t) -> date | None:
    return date.fromisoformat(t["due"]) if t.get("due") else None


def by_id(tasks: list[dict]) -> dict:
    return {t["id"]: t for t in tasks}


def open_blockers(t: dict, index: dict) -> list[dict]:
    return [b for b in (index.get(i) for i in _ids(t.get("blocked_by"))) if b and b["status"] != "done" and not b["trashed"]]


def is_blocked(t: dict, index: dict) -> bool:
    return bool(open_blockers(t, index))


def is_deferred(t: dict, today: date) -> bool:
    return bool(t.get("start")) and date.fromisoformat(t["start"]) > today


def score(t: dict, today: date, index: dict | None = None) -> int:
    pts = {1: 60, 2: 35, 3: 10}[t["priority"]]
    due = _due(t)
    if due is not None:
        d = (due - today).days
        pts += (50 + min(10, -d)) if d < 0 else 40 if d == 0 else 25 if d == 1 else 15 if d <= 3 else 8 if d <= 7 else 0
    if t["status"] == "doing":
        pts += 10
    if (t.get("est_min") or 30) <= 30:
        pts += 5
    if index is not None and is_blocked(t, index):
        pts -= 200  # blocked work always ranks below anything you can actually start
    return pts


def smart_list(name: str, tasks: list[dict], today: date) -> list[dict]:
    idx = by_id(tasks)
    live = [t for t in tasks if not t["trashed"] and t["status"] != "done"]
    if name == "inbox":
        out = [t for t in live if t["status"] == "inbox"]
    elif name == "today":
        out = [t for t in live if t["status"] in ("todo", "doing") and _due(t) and _due(t) <= today and not is_deferred(t, today)]
    elif name == "overdue":
        out = [t for t in live if _due(t) and _due(t) < today]
    elif name == "upcoming":
        out = [t for t in live if _due(t) and today < _due(t) <= today + timedelta(days=7)]
    elif name == "no_date":
        out = [t for t in live if t["status"] in ("todo", "doing") and not t["due"]]
    elif name == "waiting":
        out = [t for t in live if t["status"] == "waiting"]
    elif name == "deferred":
        out = [t for t in live if is_deferred(t, today)]
    elif name == "blocked":
        out = [t for t in live if is_blocked(t, idx)]
    elif name == "done_recent":
        return sorted([t for t in tasks if not t["trashed"] and t["status"] == "done" and t["done_at"] and (today - date.fromisoformat(t["done_at"][:10])).days <= 7],
                      key=lambda t: t["done_at"], reverse=True)
    else:
        raise ValueError(f"Unknown list: {name}")
    return sorted(out, key=lambda t: (-score(t, today, idx), t["title"].lower()))


def leaves(tasks: list[dict]) -> list[dict]:
    parents = {t["parent_id"] for t in tasks if t["parent_id"]}
    return [t for t in tasks if t["id"] not in parents and not t["trashed"]]


def project_progress(tasks: list[dict]) -> dict:
    ls = leaves(tasks)
    done = sum(1 for t in ls if t["status"] == "done")
    return {"total": len(ls), "done": done, "open": len(ls) - done, "pct": round(100 * done / len(ls)) if ls else 0}


def next_action(tasks: list[dict], today: date, index: dict | None = None) -> dict | None:
    idx = index or by_id(tasks)
    cands = [t for t in leaves(tasks) if t["status"] in ("todo", "doing") and not is_blocked(t, idx) and not is_deferred(t, today)]
    return max(cands, key=lambda t: (score(t, today), -t["id"]), default=None)


def wip(tasks: list[dict], limit: int) -> dict:
    n = sum(1 for t in tasks if not t["trashed"] and t["status"] == "doing" and not t["parent_id"])
    return {"count": n, "limit": limit, "over": n > limit}


def move_target(status: str, direction: int) -> str | None:
    """Board moves: inbox -> todo -> doing -> waiting -> done (and back)."""
    order = ["inbox"] + BOARD
    i = order.index(status) + direction
    return order[i] if 1 <= i < len(order) else None


def due_label(t: dict, today: date) -> str:
    d = _due(t)
    if d is None:
        return ""
    n = (d - today).days
    return f"{-n}d overdue" if n < 0 else "today" if n == 0 else "tomorrow" if n == 1 else f"in {n}d"
