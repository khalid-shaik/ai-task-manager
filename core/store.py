"""SQLite task store: projects, tasks (with subtasks, dependencies, recurrence), time tracking, trash and backup."""
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path

from . import recur

STATUSES = ["inbox", "todo", "doing", "waiting", "done"]
SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE COLLATE NOCASE, notes TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'active', created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tasks (id INTEGER PRIMARY KEY AUTOINCREMENT, project_id INTEGER, parent_id INTEGER, title TEXT NOT NULL, notes TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'inbox', priority INTEGER NOT NULL DEFAULT 2, due TEXT, start TEXT, est_min INTEGER, tags TEXT NOT NULL DEFAULT '', recur TEXT,
  blocked_by TEXT NOT NULL DEFAULT '', created TEXT NOT NULL, updated TEXT NOT NULL, done_at TEXT, trashed INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS time_entries (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER NOT NULL, start TEXT NOT NULL, end TEXT, minutes INTEGER, source TEXT NOT NULL DEFAULT 'timer');
CREATE INDEX IF NOT EXISTS idx_tasks_project ON tasks(project_id);
CREATE INDEX IF NOT EXISTS idx_tasks_parent ON tasks(parent_id);
CREATE INDEX IF NOT EXISTS idx_time_task ON time_entries(task_id);
"""
EDITABLE = {"project_id", "title", "notes", "priority", "due", "start", "est_min", "tags", "recur", "blocked_by", "status"}


class BlockedError(Exception):
    pass


def norm_tags(tags) -> str:
    items = tags if isinstance(tags, (list, tuple)) else str(tags or "").replace(";", ",").split(",")
    return ",".join(dict.fromkeys(t.strip().lower().lstrip("#") for t in items if t and t.strip()))


def _iso(v):
    if v is None or v == "":
        return None
    return v.isoformat() if isinstance(v, (date, datetime)) else str(v)


def _ids(v) -> list[int]:
    if isinstance(v, (list, tuple, set)):
        return sorted({int(x) for x in v})
    return sorted({int(x) for x in str(v or "").split(",") if x.strip().isdigit()})


class TaskStore:
    def __init__(self, path):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with closing(self._conn()) as c:
            c.executescript(SCHEMA)
            c.commit()

    def _conn(self):
        c = sqlite3.connect(self.path)
        c.row_factory = sqlite3.Row
        return c

    def _q(self, sql, args=()):
        with closing(self._conn()) as c:
            return [dict(r) for r in c.execute(sql, args)]

    def _x(self, sql, args=()):
        with closing(self._conn()) as c:
            cur = c.execute(sql, args)
            c.commit()
            return cur

    @staticmethod
    def _now():
        return datetime.now().isoformat(timespec="seconds")

    # ----- projects -----
    def add_project(self, name: str, notes: str = "") -> int:
        name = (name or "").strip()
        if not name:
            raise ValueError("A project needs a name.")
        existing = self.project_by_name(name)
        if existing:
            return existing["id"]
        return self._x("INSERT INTO projects (name,notes,created) VALUES (?,?,?)", (name, notes, self._now())).lastrowid

    def project_by_name(self, name: str) -> dict | None:
        r = self._q("SELECT * FROM projects WHERE name=? COLLATE NOCASE", (name.strip(),))
        return r[0] if r else None

    def projects(self, status: str | None = "active") -> list[dict]:
        return self._q("SELECT * FROM projects" + (" WHERE status=?" if status else "") + " ORDER BY name COLLATE NOCASE", (status,) if status else ())

    def update_project(self, pid: int, **f):
        f = {k: v for k, v in f.items() if k in ("name", "notes", "status")}
        if "name" in f and not str(f["name"]).strip():
            raise ValueError("A project needs a name.")
        if f:
            self._x(f"UPDATE projects SET {', '.join(f'{k}=?' for k in f)} WHERE id=?", (*f.values(), pid))

    # ----- tasks -----
    def add_task(self, title, project_id=None, parent_id=None, notes="", status=None, priority=2, due=None, start=None, est_min=None, tags="", recur_rule=None,
                 blocked_by=(), created=None, recur_text=None) -> int:
        title = (title or "").strip()
        if not title:
            raise ValueError("A task needs a title.")
        rule = recur_rule if recur_rule is not None else recur_text
        if rule:
            rule = recur.normalize(rule)
            if not rule:
                raise ValueError("That repeat rule is not valid.")
        if parent_id:
            parent = self.get_task(parent_id)
            if not parent:
                raise ValueError("The parent task does not exist.")
            if parent["parent_id"]:
                raise ValueError("Subtasks can only go one level deep.")
            project_id = project_id or parent["project_id"]
            rule = None
        if status is None:
            status = "todo" if (project_id or due or parent_id) else "inbox"
        if status not in STATUSES:
            raise ValueError(f"Unknown status: {status}")
        now = self._now()
        tid = self._x("INSERT INTO tasks (project_id,parent_id,title,notes,status,priority,due,start,est_min,tags,recur,blocked_by,created,updated,done_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (project_id, parent_id, title, notes, status, int(min(3, max(1, priority))), _iso(due), _iso(start), int(max(5, est_min)) if est_min else None,
                       norm_tags(tags), rule, ",".join(map(str, _ids(blocked_by))), _iso(created) or now, now, now if status == "done" else None)).lastrowid
        if blocked_by:
            self.update_task(tid, blocked_by=blocked_by)
        return tid

    def get_task(self, tid: int) -> dict | None:
        r = self._q("SELECT * FROM tasks WHERE id=?", (tid,))
        return r[0] if r else None

    def tasks(self, status=None, project_id=None, include_trashed=False, top_level=False) -> list[dict]:
        q, args = "SELECT * FROM tasks WHERE 1=1", []
        if not include_trashed:
            q += " AND trashed=0"
        for col, val in (("status", status), ("project_id", project_id)):
            if val is not None:
                q, args = q + f" AND {col}=?", args + [val]
        if top_level:
            q += " AND parent_id IS NULL"
        return self._q(q + " ORDER BY id", args)

    def subtasks(self, parent_id: int, include_trashed=False) -> list[dict]:
        return self._q("SELECT * FROM tasks WHERE parent_id=?" + ("" if include_trashed else " AND trashed=0") + " ORDER BY id", (parent_id,))

    def _would_cycle(self, tid: int, blockers: list[int]) -> bool:
        by = {t["id"]: _ids(t["blocked_by"]) for t in self._q("SELECT id, blocked_by FROM tasks")}
        seen, stack = set(), list(blockers)
        while stack:
            x = stack.pop()
            if x == tid:
                return True
            if x in seen:
                continue
            seen.add(x)
            stack.extend(by.get(x, []))
        return False

    def update_task(self, tid: int, **f):
        f = {k: v for k, v in f.items() if k in EDITABLE}
        if not f:
            return
        if "title" in f and not str(f["title"]).strip():
            raise ValueError("A task needs a title.")
        if "priority" in f:
            f["priority"] = int(min(3, max(1, f["priority"])))
        if "est_min" in f:
            f["est_min"] = int(max(5, f["est_min"])) if f["est_min"] else None
        if "tags" in f:
            f["tags"] = norm_tags(f["tags"])
        for k in ("due", "start"):
            if k in f:
                f[k] = _iso(f[k])
        if "recur" in f:
            r = recur.normalize(f["recur"]) if f["recur"] else None
            if f["recur"] and not r:
                raise ValueError("That repeat rule is not valid.")
            f["recur"] = r
        if "blocked_by" in f:
            ids = [i for i in _ids(f["blocked_by"]) if self.get_task(i)]
            if self._would_cycle(tid, ids):
                raise ValueError("That would create a circular dependency.")
            f["blocked_by"] = ",".join(map(str, ids))
        if "status" in f and f["status"] not in STATUSES:
            raise ValueError(f"Unknown status: {f['status']}")
        f["updated"] = self._now()
        self._x(f"UPDATE tasks SET {', '.join(f'{k}=?' for k in f)} WHERE id=?", (*f.values(), tid))

    def set_status(self, tid: int, status: str, when: datetime | None = None) -> dict:
        t = self.get_task(tid)
        if not t:
            raise KeyError(tid)
        if status == "done":
            return self.complete(tid, when)
        if status == "doing":
            open_blockers = [b for b in (self.get_task(i) for i in _ids(t["blocked_by"])) if b and b["status"] != "done" and not b["trashed"]]
            if open_blockers:
                raise BlockedError("Blocked by: " + ", ".join(b["title"] for b in open_blockers))
        self.update_task(tid, status=status)
        if t["status"] == "done":
            self._x("UPDATE tasks SET done_at=NULL WHERE id=?", (tid,))
        return {"completed": None, "next": None, "subtasks_closed": 0}

    def complete(self, tid: int, when: datetime | None = None) -> dict:
        t = self.get_task(tid)
        if not t:
            raise KeyError(tid)
        when = when or datetime.now()
        stamp = when.isoformat(timespec="seconds")
        closed = 0
        subs = self.subtasks(tid)
        for s in subs:
            if s["status"] != "done":
                self._x("UPDATE tasks SET status='done', done_at=?, updated=? WHERE id=?", (stamp, stamp, s["id"]))
                closed += 1
        run = self.running()
        if run and run["task_id"] in {tid, *[s["id"] for s in subs]}:
            self.stop_timer(when)
        self._x("UPDATE tasks SET status='done', done_at=?, updated=? WHERE id=?", (stamp, stamp, tid))
        new_id = None
        if t["recur"] and not t["parent_id"]:
            due = date.fromisoformat(t["due"]) if t["due"] else None
            nd = recur.next_due(t["recur"], due, when.date())
            start = None
            if t["start"] and due:
                start = nd - (due - date.fromisoformat(t["start"]))
            new_id = self.add_task(t["title"], t["project_id"], None, t["notes"], "todo", t["priority"], nd, start, t["est_min"], t["tags"], recur_rule=t["recur"])
            for s in subs:
                self.add_task(s["title"], t["project_id"], new_id, s["notes"], "todo", s["priority"], None, None, s["est_min"], s["tags"])
        return {"completed": tid, "next": new_id, "subtasks_closed": closed}

    def reopen(self, tid: int):
        self.set_status(tid, "todo")

    # ----- trash -----
    def trash(self, tid: int):
        ids = [tid] + [s["id"] for s in self.subtasks(tid, True)]
        self._x(f"UPDATE tasks SET trashed=1, updated=? WHERE id IN ({','.join('?' * len(ids))})", (self._now(), *ids))
        run = self.running()
        if run and run["task_id"] in ids:
            self.stop_timer()

    def restore_task(self, tid: int):
        ids = [tid] + [s["id"] for s in self.subtasks(tid, True)]
        self._x(f"UPDATE tasks SET trashed=0, updated=? WHERE id IN ({','.join('?' * len(ids))})", (self._now(), *ids))

    def trashed(self) -> list[dict]:
        return self._q("SELECT * FROM tasks WHERE trashed=1 AND (parent_id IS NULL OR parent_id NOT IN (SELECT id FROM tasks WHERE trashed=1)) ORDER BY updated DESC")

    def purge(self, tid: int):
        ids = [tid] + [s["id"] for s in self.subtasks(tid, True)]
        marks = ",".join("?" * len(ids))
        self._x(f"DELETE FROM time_entries WHERE task_id IN ({marks})", ids)
        self._x(f"DELETE FROM tasks WHERE id IN ({marks})", ids)
        for t in self._q("SELECT id, blocked_by FROM tasks WHERE blocked_by != ''"):
            keep = [i for i in _ids(t["blocked_by"]) if i not in ids]
            if len(keep) != len(_ids(t["blocked_by"])):
                self._x("UPDATE tasks SET blocked_by=? WHERE id=?", (",".join(map(str, keep)), t["id"]))

    def empty_trash(self) -> int:
        n = 0
        for t in self.trashed():
            self.purge(t["id"])
            n += 1
        return n

    # ----- time tracking -----
    def running(self) -> dict | None:
        r = self._q("SELECT * FROM time_entries WHERE end IS NULL ORDER BY id DESC LIMIT 1")
        return {"id": r[0]["id"], "task_id": r[0]["task_id"], "start": r[0]["start"]} if r else None

    def start_timer(self, tid: int, now: datetime | None = None):
        if not self.get_task(tid):
            raise KeyError(tid)
        now = now or datetime.now()
        if self.running():
            self.stop_timer(now)
        self._x("INSERT INTO time_entries (task_id,start,source) VALUES (?,?, 'timer')", (tid, now.isoformat(timespec="seconds")))

    def stop_timer(self, now: datetime | None = None) -> int:
        run = self.running()
        if not run:
            return 0
        now = now or datetime.now()
        mins = max(0, round((now - datetime.fromisoformat(run["start"])).total_seconds() / 60))
        self._x("UPDATE time_entries SET end=?, minutes=? WHERE id=?", (now.isoformat(timespec="seconds"), mins, run["id"]))
        return mins

    def add_manual(self, tid: int, minutes: int, day: date | None = None):
        if minutes <= 0:
            raise ValueError("Minutes must be positive.")
        if not self.get_task(tid):
            raise KeyError(tid)
        d = datetime.combine(day or date.today(), datetime.min.time()).replace(hour=12)
        self._x("INSERT INTO time_entries (task_id,start,end,minutes,source) VALUES (?,?,?,?, 'manual')", (tid, d.isoformat(timespec="seconds"), d.isoformat(timespec="seconds"), int(minutes)))

    def entries(self, tid: int | None = None, since: date | None = None) -> list[dict]:
        q, args = "SELECT * FROM time_entries WHERE end IS NOT NULL", []
        if tid is not None:
            q, args = q + " AND task_id=?", args + [tid]
        if since:
            q, args = q + " AND substr(start,1,10)>=?", args + [since.isoformat()]
        return self._q(q + " ORDER BY start DESC, id DESC", args)

    def tracked_minutes(self, tid: int, now: datetime | None = None) -> int:
        done = self._q("SELECT COALESCE(SUM(minutes),0) AS m FROM time_entries WHERE task_id=? AND end IS NOT NULL", (tid,))[0]["m"]
        run = self.running()
        if run and run["task_id"] == tid:
            done += max(0, round(((now or datetime.now()) - datetime.fromisoformat(run["start"])).total_seconds() / 60))
        return int(done)

    # ----- backup -----
    def backup(self) -> dict:
        return {"version": 1, "projects": self._q("SELECT * FROM projects"), "tasks": self._q("SELECT * FROM tasks"), "time_entries": self._q("SELECT * FROM time_entries")}

    def restore_backup(self, data: dict):
        if not isinstance(data, dict) or not {"projects", "tasks", "time_entries"} <= set(data):
            raise ValueError("That is not a valid backup file.")
        with closing(self._conn()) as c:
            for t in ("projects", "tasks", "time_entries"):
                c.execute(f"DELETE FROM {t}")
                for row in data[t]:
                    cols = [k for k in row if k in {r[1] for r in c.execute(f"PRAGMA table_info({t})")}]
                    c.execute(f"INSERT INTO {t} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", [row[k] for k in cols])
            c.commit()

    def reset(self):
        for t in ("projects", "tasks", "time_entries"):
            self._x(f"DELETE FROM {t}")
