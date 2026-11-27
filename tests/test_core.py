import csv
import io
import json
from datetime import date, datetime, timedelta

import pytest

from core import export, llm, logic, parser, recur, review, sample, stats
from core.store import BlockedError, TaskStore

TODAY = date(2026, 11, 4)  # Wednesday


@pytest.fixture
def store(tmp_path):
    return TaskStore(tmp_path / "t.db")


@pytest.fixture
def loaded(store):
    sample.load_sample(store, TODAY)
    return store


# ---------- recurrence ----------
@pytest.mark.parametrize("raw,expected", [("daily", "daily"), ("WEEKLY:Thu,mon,mon", "weekly:mon,thu"), ("after:every:3:d", "after:every:3:d"), ("every:0:d", None), ("fortnightly", None),
                                          ("weekly:xyz", None), ("", None), ("every:2:w", "every:2:w")])
def test_normalize(raw, expected):
    assert recur.normalize(raw) == expected


@pytest.mark.parametrize("text,rule,title", [
    ("Send invoices every month", "monthly", "Send invoices"), ("Water plants every 3 days", "every:3:d", "Water plants"), ("Review PRs every! 2 weeks", "after:every:2:w", "Review PRs"),
    ("Standup every Monday, Thursday", "weekly:mon,thu", "Standup"), ("Yoga every sat", "weekly:sat", "Yoga"), ("Gym every weekday", "weekdays", "Gym"),
    ("Book flights every year", "yearly", "Book flights"), ("Call mom daily", "daily", "Call mom"), ("Plan every 18 months", "every:18:m", "Plan"), ("Just a task", None, "Just a task"),
])
def test_parse_phrase(text, rule, title):
    r, rest = recur.parse_phrase(text)
    assert r == rule and rest.strip() == title or (r == rule and title in " ".join(rest.split()))


def test_month_is_not_mistaken_for_monday():
    assert recur.parse_phrase("report every month")[0] == "monthly"
    assert recur.parse_phrase("sync every mon")[0] == "weekly:mon"


def test_describe():
    assert recur.describe("after:every:2:w") == "every 2 weeks (after completion)" and recur.describe("weekly:thu,mon") == "every Mon, Thu"
    assert recur.describe("weekdays") == "every weekday" and recur.describe(None) == "" and recur.describe("nonsense") == ""


def test_next_due_rules():
    assert recur.next_due("daily", date(2026, 10, 1), TODAY) == date(2026, 11, 5)  # late tasks never pile up overdue copies
    assert recur.next_due("weekly:mon,thu", date(2026, 11, 2), TODAY) == date(2026, 11, 5)
    assert recur.next_due("after:every:3:d", date(2026, 11, 1), TODAY) == date(2026, 11, 7)  # counted from completion
    assert recur.next_due("every:3:d", date(2026, 11, 4), TODAY) == date(2026, 11, 7)  # counted from the due date
    assert recur.next_due("weekdays", date(2026, 11, 6), date(2026, 11, 6)) == date(2026, 11, 9)  # Friday -> Monday
    assert recur.next_due("monthly", date(2026, 1, 31), date(2026, 1, 31)) == date(2026, 2, 28)
    assert recur.next_due("yearly", date(2024, 2, 29), date(2024, 2, 29)) == date(2025, 2, 28)
    assert recur.next_due("daily", None, TODAY) == date(2026, 11, 5)
    with pytest.raises(ValueError):
        recur.next_due("sometimes", None, TODAY)


# ---------- quick capture ----------
def test_quick_capture():
    r = parser.parse_quick_add('Send invoices every month +"Admin Work" #money #Finance p1 30m tomorrow', TODAY)
    assert (r["title"], r["project"], r["tags"], r["priority"], r["est_min"], r["due"], r["recur"]) == (
        "Send invoices", "Admin Work", ["money", "finance"], 1, 30, date(2026, 11, 5), "monthly")
    r = parser.parse_quick_add("Write blog post +Portfolio 1h30m by friday", TODAY)
    assert (r["project"], r["est_min"], r["due"], r["title"]) == ("Portfolio", 90, date(2026, 11, 6), "Write blog post")
    assert parser.parse_quick_add("Buy milk", TODAY)["due"] is None
    assert parser.parse_quick_add("tomorrow", TODAY)["title"] == "tomorrow" and parser.parse_quick_add("Submit report!", TODAY)["priority"] == 2
    assert parser.parse_quick_add("Pay rent 12 nov !high", TODAY)["priority"] == 1 and parser.parse_quick_add("Renew passport Jan 5", TODAY)["due"] == date(2027, 1, 5)
    assert parser.parse_quick_add("Call back at 10:30", TODAY)["est_min"] is None and parser.parse_quick_add("  ", TODAY)["title"] == ""


# ---------- store: projects and tasks ----------
def test_projects_dedupe_case_insensitively(store):
    a = store.add_project("Portfolio")
    assert store.add_project(" portfolio ") == a and store.project_by_name("PORTFOLIO")["id"] == a
    with pytest.raises(ValueError):
        store.add_project("  ")
    store.update_project(a, status="archived")
    assert store.projects() == [] and len(store.projects(None)) == 1


def test_add_task_defaults_and_validation(store):
    p = store.add_project("P")
    inbox, with_project, with_due = store.add_task("Loose"), store.add_task("In project", p), store.add_task("Dated", due=TODAY)
    assert [store.get_task(i)["status"] for i in (inbox, with_project, with_due)] == ["inbox", "todo", "todo"]
    for bad in ({"title": "  "}, {"title": "x", "status": "weird"}, {"title": "x", "recur_rule": "sometimes"}):
        with pytest.raises(ValueError):
            store.add_task(**bad)
    t = store.get_task(store.add_task("Clamp", priority=9, est_min=1, tags="#A, b ,a"))
    assert t["priority"] == 3 and t["est_min"] == 5 and t["tags"] == "a,b"


def test_subtasks_inherit_project_and_stay_one_level(store):
    p = store.add_project("P")
    parent = store.add_task("Parent", p)
    sub = store.add_task("Sub", None, parent)
    assert store.get_task(sub)["project_id"] == p and store.get_task(sub)["status"] == "todo"
    with pytest.raises(ValueError, match="one level"):
        store.add_task("Too deep", None, sub)
    with pytest.raises(ValueError, match="does not exist"):
        store.add_task("Orphan", None, 999)
    assert [s["id"] for s in store.subtasks(parent)] == [sub]
    assert store.add_task("Sub recur", None, parent, recur_rule="daily") and store.get_task(store.subtasks(parent)[-1]["id"])["recur"] is None  # subtasks never repeat


def test_update_task_validation_and_cycles(store):
    a, b, c = (store.add_task(n, due=TODAY) for n in "abc")
    store.update_task(a, est_min=1, tags="X, x", priority=0, recur="every monday" and "weekly:mon", bogus="ignored")
    t = store.get_task(a)
    assert t["est_min"] == 5 and t["tags"] == "x" and t["priority"] == 1 and t["recur"] == "weekly:mon"
    store.update_task(a, est_min=0, recur="")
    assert store.get_task(a)["est_min"] is None and store.get_task(a)["recur"] is None
    for bad in ({"title": " "}, {"status": "nope"}, {"recur": "whenever"}):
        with pytest.raises(ValueError):
            store.update_task(a, **bad)
    store.update_task(b, blocked_by=[a])
    store.update_task(c, blocked_by=[b])
    with pytest.raises(ValueError, match="circular"):
        store.update_task(a, blocked_by=[c])
    with pytest.raises(ValueError, match="circular"):
        store.update_task(a, blocked_by=[a])
    store.update_task(c, blocked_by=[b, 999])  # unknown ids are ignored
    assert store.get_task(c)["blocked_by"] == str(b)


def test_blocked_tasks_cannot_start_until_blockers_finish(store):
    a = store.add_task("a", due=TODAY)
    b = store.add_task("b", due=TODAY, blocked_by=[a])
    with pytest.raises(BlockedError, match="a"):
        store.set_status(b, "doing")
    store.set_status(b, "waiting")  # other moves are allowed
    store.complete(a)
    store.set_status(b, "doing")
    assert store.get_task(b)["status"] == "doing"


def test_complete_closes_subtasks_and_spawns_the_next_occurrence(store):
    p = store.add_project("Home")
    t = store.add_task("Clean", p, due=date(2026, 10, 20), start=date(2026, 10, 18), recur_rule="weekly:mon", est_min=30, tags="chores")
    s1, s2 = store.add_task("Kitchen", None, t), store.add_task("Bathroom", None, t)
    store.complete(s1, datetime(2026, 10, 21, 9))
    r = store.complete(t, datetime(2026, 11, 4, 9))
    assert r["subtasks_closed"] == 1 and store.get_task(s2)["status"] == "done"
    nxt = store.get_task(r["next"])
    assert nxt["due"] == "2026-11-09" and nxt["start"] == "2026-11-07" and nxt["status"] == "todo" and nxt["tags"] == "chores" and nxt["project_id"] == p and nxt["recur"] == "weekly:mon"
    assert [(s["title"], s["status"]) for s in store.subtasks(nxt["id"])] == [("Kitchen", "todo"), ("Bathroom", "todo")]  # the checklist comes back fresh
    plain = store.add_task("One-off", due=TODAY)
    assert store.complete(plain)["next"] is None


def test_reopen_and_status_moves(store):
    t = store.add_task("x", due=TODAY)
    store.complete(t, datetime(2026, 11, 4, 9))
    assert store.get_task(t)["done_at"] == "2026-11-04T09:00:00"
    store.reopen(t)
    assert store.get_task(t)["status"] == "todo" and store.get_task(t)["done_at"] is None
    with pytest.raises(KeyError):
        store.set_status(999, "todo")


def test_trash_restore_purge_cascade(store):
    a = store.add_task("a", due=TODAY)
    sub = store.add_task("sub", None, a)
    b = store.add_task("b", due=TODAY, blocked_by=[a])
    store.start_timer(sub)
    store.trash(a)
    assert {t["id"] for t in store.tasks()} == {b} and store.running() is None  # trashing stops its timer
    assert [t["id"] for t in store.trashed()] == [a] and store.get_task(sub)["trashed"] == 1
    store.restore_task(a)
    assert {t["id"] for t in store.tasks()} == {a, sub, b} and store.trashed() == []
    store.add_manual(sub, 10)
    store.trash(a)
    store.purge(a)
    assert store.get_task(a) is None and store.get_task(sub) is None and store.get_task(b)["blocked_by"] == "" and store.entries() == []
    c = store.add_task("c", due=TODAY)
    store.trash(c)
    assert store.empty_trash() == 1 and store.get_task(c) is None


# ---------- time tracking ----------
def test_timer_flow(store):
    a, b = store.add_task("a", due=TODAY), store.add_task("b", due=TODAY)
    assert store.stop_timer() == 0 and store.running() is None
    store.start_timer(a, datetime(2026, 11, 4, 9, 0))
    assert store.running()["task_id"] == a and store.tracked_minutes(a, datetime(2026, 11, 4, 9, 20)) == 20
    store.start_timer(b, datetime(2026, 11, 4, 9, 45))  # starting another timer stops the first one
    assert store.running()["task_id"] == b and store.tracked_minutes(a) == 45
    assert store.stop_timer(datetime(2026, 11, 4, 10, 0)) == 15 and store.running() is None
    store.add_manual(a, 30, date(2026, 11, 3))
    assert store.tracked_minutes(a) == 75 and len(store.entries(a)) == 2 and len(store.entries(since=date(2026, 11, 4))) == 2
    for bad in (0, -5):
        with pytest.raises(ValueError):
            store.add_manual(a, bad)
    for fn in (store.start_timer, lambda i: store.add_manual(i, 5)):
        with pytest.raises(KeyError):
            fn(999)


def test_completing_a_task_stops_its_timer(store):
    a = store.add_task("a", due=TODAY)
    store.start_timer(a, datetime(2026, 11, 4, 9, 0))
    store.complete(a, datetime(2026, 11, 4, 9, 30))
    assert store.running() is None and store.tracked_minutes(a) == 30


# ---------- backup ----------
def test_backup_roundtrip_and_invalid_files(loaded, tmp_path):
    data = json.loads(export.backup_json(loaded))
    other = TaskStore(tmp_path / "other.db")
    other.add_task("will be replaced")
    other.restore_backup(data)
    assert [t["title"] for t in other.tasks(include_trashed=True)] == [t["title"] for t in loaded.tasks(include_trashed=True)]
    assert len(other.entries()) == len(loaded.entries()) and len(other.projects(None)) == 3
    for bad in ({}, {"projects": []}, [], "x"):
        with pytest.raises(ValueError):
            other.restore_backup(bad)
    other.reset()
    assert other.tasks() == [] and other.projects(None) == []


# ---------- logic ----------
def test_smart_lists_on_sample(loaded):
    ts = loaded.tasks()
    names = lambda n: [t["title"] for t in logic.smart_list(n, ts, TODAY)]
    assert set(names("inbox")) == {"Look into a SQL course", "Idea: a data blog"}
    assert names("overdue") == ["Renew passport"] and "Update resume with latest projects" in names("today") and "Renew passport" in names("today")
    assert "Hear back from recruiter at Contoso" in names("waiting") and set(names("blocked")) == {"Deploy the portfolio site", "Add a contact form"}
    assert all(t["due"] and TODAY < date.fromisoformat(t["due"]) <= TODAY + timedelta(days=7) for t in logic.smart_list("upcoming", ts, TODAY))
    assert len(logic.smart_list("done_recent", ts, TODAY)) == 3 and "Redesign the logo" in names("no_date")
    with pytest.raises(ValueError):
        logic.smart_list("nope", ts, TODAY)


def test_deferred_tasks_hide_until_their_start_date(store):
    t = store.add_task("Later", due=TODAY, start=TODAY + timedelta(days=3))
    ts = store.tasks()
    assert logic.is_deferred(ts[0], TODAY) and [x["id"] for x in logic.smart_list("deferred", ts, TODAY)] == [t] and logic.smart_list("today", ts, TODAY) == []
    assert logic.smart_list("today", ts, TODAY + timedelta(days=3))[0]["id"] == t


def test_scoring_blocking_and_next_action(store):
    p = store.add_project("P")
    hi = store.add_task("hi", p, priority=1, due=TODAY)
    lo = store.add_task("lo", p, priority=3, due=TODAY + timedelta(days=9))
    blk = store.add_task("blocked", p, priority=1, due=TODAY, blocked_by=[lo])
    ts = store.tasks()
    idx = logic.by_id(ts)
    assert logic.score(idx[hi], TODAY) > logic.score(idx[lo], TODAY) and logic.score(idx[blk], TODAY, idx) < 0
    assert logic.next_action(ts, TODAY)["id"] == hi
    store.complete(hi)
    assert logic.next_action(store.tasks(), TODAY)["id"] == lo  # the blocked task is skipped
    store.complete(lo)
    store.complete(blk)
    assert logic.next_action(store.tasks(), TODAY) is None


def test_project_progress_counts_leaves_only(store):
    p = store.add_project("P")
    parent = store.add_task("parent", p)
    a, b = store.add_task("a", None, parent), store.add_task("b", None, parent)
    solo = store.add_task("solo", p)
    store.complete(a)
    prog = logic.project_progress(store.tasks(project_id=p))
    assert prog == {"total": 3, "done": 1, "open": 2, "pct": 33}
    assert logic.project_progress([])["pct"] == 0


def test_wip_and_board_moves():
    mk = lambda i, s: {"id": i, "status": s, "trashed": 0, "parent_id": None}
    assert logic.wip([mk(1, "doing"), mk(2, "doing"), mk(3, "todo")], 2) == {"count": 2, "limit": 2, "over": False}
    assert logic.wip([mk(i, "doing") for i in range(4)], 3)["over"]
    assert [logic.move_target("inbox", 1), logic.move_target("todo", 1), logic.move_target("doing", 1), logic.move_target("waiting", 1), logic.move_target("done", 1)] == ["todo", "doing", "waiting", "done", None]
    assert logic.move_target("todo", -1) is None and logic.move_target("done", -1) == "waiting"
    t = lambda n: {"due": (TODAY + timedelta(days=n)).isoformat()}
    assert [logic.due_label(t(n), TODAY) for n in (-2, 0, 1, 5)] == ["2d overdue", "today", "tomorrow", "in 5d"] and logic.due_label({"due": None}, TODAY) == ""


# ---------- review / stats ----------
def test_weekly_review_on_sample(loaded):
    rv = review.weekly_review(loaded.tasks(), loaded.projects(), loaded.entries(), TODAY)
    assert len(rv["inbox"]) == 2 and [t["title"] for t in rv["overdue"]] == ["Renew passport"] and [t["title"] for t in rv["stale"]] == ["Redesign the logo"]
    assert [t["title"] for t in rv["waiting_old"]] == ["Hear back from recruiter at Contoso"] and len(rv["done_week"]) == 3 and rv["minutes_week"] == 255
    assert any("inbox" in t.lower() for t in rv["tips"]) and rv["no_next"] == [] and rv["finished"] == []


def test_review_finds_projects_without_a_next_action_and_finished_ones(store):
    stuck, done, empty = store.add_project("Stuck"), store.add_project("Done"), store.add_project("Empty")
    a = store.add_task("a", stuck)
    store.add_task("b", stuck, blocked_by=[a])
    store.set_status(a, "waiting")  # the only unblocked task is waiting, so nothing can be done
    d = store.add_task("d", done)
    store.complete(d)
    rv = review.weekly_review(store.tasks(), store.projects(), store.entries(), TODAY)
    assert {p["name"] for p in rv["no_next"]} == {"Stuck", "Empty"} and [p["name"] for p in rv["finished"]] == ["Done"]
    assert review.weekly_review([], [], [], TODAY)["tips"] == ["Everything is under control. Plan next week's top three."]


def test_stats_on_sample(loaded):
    ts = loaded.tasks()
    thr = stats.throughput(ts, TODAY)
    assert len(thr) == 8 and sum(n for _, n in thr) == 12 and thr[-1][1] == 1
    cs = stats.cycle_summary(ts)
    assert cs["count"] == 12 and 4 < cs["median"] < 7 and cs["p85"] >= cs["median"] and stats.cycle_summary([]) is None
    mins = {t["id"]: loaded.tracked_minutes(t["id"]) for t in ts}
    assert 1.0 < stats.estimate_accuracy(ts, mins) < 1.4 and stats.estimate_accuracy([], {}) is None
    tp = stats.time_by_project(ts, loaded.entries(), loaded.projects(None))
    assert list(tp) == ["Job search", "Portfolio site", "Home & life"] and tp["Job search"] == 385
    site = [t for t in ts if t["project_id"] == loaded.project_by_name("Portfolio site")["id"]]
    bu = stats.burnup(site, TODAY)
    assert len(bu) == 8 and all(a["scope"] >= b["scope"] and a["done"] <= a["scope"] for a, b in zip(bu[::-1], bu[::-1][1:])) and bu[-1]["scope"] == len(logic.leaves(site))


# ---------- export / import ----------
def test_exports(loaded):
    ts, ps = loaded.tasks(), loaded.projects(None)
    rows = list(csv.DictReader(io.StringIO(export.tasks_csv(ts, ps))))
    assert len(rows) == len(ts) and rows[0]["project"] == "Job search" and any(r["repeats"] == "every 3 days" for r in rows)
    md = export.project_md(loaded.project_by_name("Portfolio site"), ts, loaded.entries(), TODAY)
    assert md.startswith("# Portfolio site") and "## In progress" in md and "- [ ] Write README for each project (due 2026-11-07)" in md and "- [x]" in md
    text = export.due_ics(ts, datetime(2026, 11, 4, 8, 0))
    assert text.count("BEGIN:VEVENT") == len([t for t in ts if t["due"] and t["status"] != "done"]) and "RRULE:FREQ=MONTHLY" in text and "DTSTART;VALUE=DATE:20261104" in text
    assert all(len(l.encode()) <= 75 for l in text.split("\r\n")) and export.due_ics([]).count("VEVENT") == 0


def test_import_from_productivity_manager(store):
    text = ("id,title,category,priority,est_min,due,status,created,done_at,actual_min,notes\n"
            "1,Finish SQL set,study,1,90,2026-11-05,open,2026-11-01T10:00:00,,,hard one\n"
            "2,Old task,admin,3,30,,done,2026-10-01T10:00:00,2026-10-03T12:00:00,45,\n"
            "3,,x,2,,,open,,,,\n")
    r = export.import_p5_csv(text, store)
    assert r == {"added": 2, "skipped": 1}
    a, b = store.tasks()
    assert (a["title"], a["priority"], a["est_min"], a["tags"], a["status"], a["notes"]) == ("Finish SQL set", 1, 90, "study", "todo", "hard one")
    assert b["status"] == "done" and b["done_at"] == "2026-10-03T12:00:00" and store.tracked_minutes(b["id"]) == 45
    with pytest.raises(ValueError):
        export.import_p5_csv("name,x\na,b", store)


# ---------- llm / sample ----------
def test_llm_helpers():
    assert llm.parse_json('x {"a": 1} y') == {"a": 1}
    with pytest.raises(ValueError):
        llm.parse_json("none")
    subs = llm.normalize_subtasks({"subtasks": [{"title": "A", "est_min": "23"}, {"title": ""}, "bad", {"title": "B", "est_min": 9999}, {"title": "C", "est_min": "x"}, {"title": None}]})
    assert subs == [{"title": "A", "est_min": 25}, {"title": "B", "est_min": 240}, {"title": "C", "est_min": 30}]
    t = llm.template_subtasks("Write report", 100)
    assert len(t) == 3 and sum(s["est_min"] for s in t) == 100 and llm.template_subtasks("x", None)[1]["est_min"] >= 10
    assert llm.normalize_summary({"summary": " s ", "wins": "x", "focus": ["a", ""]}) == {"summary": "s", "wins": [], "focus": ["a"]}


def test_sample_is_idempotent_and_consistent(store):
    assert sample.load_sample(store, TODAY) == 29 and sample.load_sample(store, TODAY) == 0
    deploy = next(t for t in store.tasks() if t["title"] == "Deploy the portfolio site")
    assert logic.is_blocked(deploy, logic.by_id(store.tasks())) and store.running() is None
