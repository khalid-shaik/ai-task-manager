"""CSV / Markdown / calendar exports and import from the AI Productivity Manager (Project 5)."""
import csv
import io
import json
from datetime import date, datetime, timedelta, timezone

from . import logic
from .recur import describe
from .store import TaskStore


def tasks_csv(tasks: list[dict], projects: list[dict]) -> str:
    names = {p["id"]: p["name"] for p in projects}
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["id", "title", "project", "status", "priority", "due", "start", "est_min", "tags", "repeats", "blocked_by", "created", "done_at", "notes"])
    for t in tasks:
        if not t["trashed"]:
            w.writerow([t["id"], t["title"], names.get(t["project_id"], ""), t["status"], logic.PRIORITY_NAME[t["priority"]], t["due"] or "", t["start"] or "", t["est_min"] or "",
                        t["tags"], describe(t["recur"]), t["blocked_by"], t["created"], t["done_at"] or "", t["notes"]])
    return buf.getvalue()


def backup_json(store: TaskStore) -> str:
    return json.dumps(store.backup(), indent=2, ensure_ascii=False)


def project_md(project: dict, tasks: list[dict], entries: list[dict], today: date) -> str:
    pt = [t for t in tasks if t["project_id"] == project["id"] and not t["trashed"]]
    prog = logic.project_progress(pt)
    mins = {t["id"]: sum(e["minutes"] or 0 for e in entries if e["task_id"] == t["id"]) for t in pt}
    out = [f"# {project['name']}", "", f"Progress: **{prog['pct']}%** ({prog['done']} of {prog['total']} tasks done) · tracked time: {sum(mins.values()) // 60}h {sum(mins.values()) % 60}m", ""]
    if project.get("notes"):
        out += [project["notes"], ""]
    for label, status in (("In progress", "doing"), ("To do", "todo"), ("Waiting", "waiting"), ("Done", "done")):
        group = [t for t in pt if t["status"] == status and not t["parent_id"]]
        if group:
            out.append(f"## {label}")
            for t in sorted(group, key=lambda t: (t["due"] or "9999", t["id"])):
                out.append(f"- [{'x' if status == 'done' else ' '}] {t['title']}" + (f" (due {t['due']})" if t["due"] else "") + (f" · {describe(t['recur'])}" if t["recur"] else ""))
                for s in (x for x in pt if x["parent_id"] == t["id"]):
                    out.append(f"  - [{'x' if s['status'] == 'done' else ' '}] {s['title']}")
            out.append("")
    return "\n".join(out)


def _esc(s: str) -> str:
    return str(s).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r", "").replace("\n", "\\n")


def _fold(line: str, limit: int = 73) -> str:
    out, cur = [], ""
    for ch in line:
        if len((cur + ch).encode()) > limit:
            out.append(cur)
            cur = ch
        else:
            cur += ch
    out.append(cur)
    return "\r\n ".join(out)


def due_ics(tasks: list[dict], now: datetime | None = None) -> str:
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//AI Task Manager//EN", "CALSCALE:GREGORIAN", "X-WR-CALNAME:Task due dates"]
    for t in tasks:
        if t["trashed"] or t["status"] == "done" or not t["due"]:
            continue
        d = date.fromisoformat(t["due"])
        lines += ["BEGIN:VEVENT", f"UID:task-{t['id']}-{d:%Y%m%d}@ai-tasks", f"DTSTAMP:{stamp}", f"DTSTART;VALUE=DATE:{d:%Y%m%d}", f"DTEND;VALUE=DATE:{d + timedelta(days=1):%Y%m%d}", f"SUMMARY:{_esc(t['title'])}"]
        if t["notes"]:
            lines.append(f"DESCRIPTION:{_esc(t['notes'][:300])}")
        if t["recur"] and t["recur"].replace("after:", "") in ("daily", "weekly", "monthly", "yearly"):
            lines.append("RRULE:FREQ=" + {"daily": "DAILY", "weekly": "WEEKLY", "monthly": "MONTHLY", "yearly": "YEARLY"}[t["recur"].replace("after:", "")])
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(l) for l in lines) + "\r\n"


def import_p5_csv(text: str, store: TaskStore) -> dict:
    """Import the tasks.csv exported by the AI Productivity Manager (Project 5)."""
    rows = list(csv.DictReader(io.StringIO((text or "").lstrip("\ufeff"))))
    if not rows or "title" not in rows[0]:
        raise ValueError("This does not look like a tasks CSV (no 'title' column).")
    added = skipped = 0
    for r in rows:
        title = (r.get("title") or "").strip()
        if not title:
            skipped += 1
            continue
        try:
            pri = int(r.get("priority") or 2)
        except ValueError:
            pri = 2
        done = (r.get("status") or "").strip().lower() == "done"
        try:
            est = int(float(r["est_min"])) if r.get("est_min") else None
        except ValueError:
            est = None
        tid = store.add_task(title, None, None, r.get("notes") or "", "done" if done else "todo", pri, (r.get("due") or None), None, est, r.get("category") or "",
                             created=(r.get("created") or None))
        if done and r.get("done_at"):
            store._x("UPDATE tasks SET done_at=? WHERE id=?", (r["done_at"], tid))
        if done and r.get("actual_min"):
            try:
                store.add_manual(tid, int(float(r["actual_min"])), date.fromisoformat(r["done_at"][:10]) if r.get("done_at") else None)
            except (ValueError, TypeError):
                pass
        added += 1
    return {"added": added, "skipped": skipped}
