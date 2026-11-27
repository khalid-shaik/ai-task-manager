"""Sample data: three projects, recurring tasks, dependencies, a few weeks of history and tracked time."""
from datetime import date, datetime, timedelta

from .store import TaskStore


def _dt(today: date, days_ago: int, hour: int = 10) -> datetime:
    return datetime.combine(today - timedelta(days=days_ago), datetime.min.time()).replace(hour=hour)


def load_sample(store: TaskStore, today: date) -> int:
    if store.projects(None):
        return 0
    d = lambda n: today + timedelta(days=n)
    job, site, home = store.add_project("Job search", "Land a data analyst role"), store.add_project("Portfolio site"), store.add_project("Home & life")
    # history (done tasks over the last 6 weeks, with created dates, for flow charts)
    hist = [(job, "Research target companies", 38, 33, 60, 75), (job, "Draft master resume", 34, 28, 90, 110), (site, "Pick a site theme", 30, 27, 30, 25), (site, "Write about page", 27, 21, 60, 70),
            (job, "Ask Rahul for a referral", 24, 22, 20, 15), (site, "Add project screenshots", 20, 14, 45, 60), (job, "Mock interview with a friend", 18, 12, 45, 50),
            (home, "Book dentist", 15, 13, 15, 10), (site, "Set up GitHub Pages", 12, 9, 30, 45), (job, "Apply to 3 roles", 10, 5, 60, 90), (home, "Sort out tax documents", 9, 3, 90, 120),
            (job, "Update LinkedIn headline", 6, 2, 20, 20)]
    for pid, title, created, done, est, actual in hist:
        tid = store.add_task(title, pid, status="todo", priority=2, est_min=est, created=_dt(today, created, 9))
        store.complete(tid, _dt(today, done, 17))
        store.add_manual(tid, actual, today - timedelta(days=done))
    # open work
    apply = store.add_task("Apply to 5 data analyst roles", job, due=d(2), priority=1, est_min=150, tags="applications", created=_dt(today, 6))
    for t in ("Shortlist 5 roles", "Tailor resume for each", "Submit applications"):
        store.add_task(t, None, apply, est_min=45, created=_dt(today, 6))
    resume = store.add_task("Update resume with latest projects", job, status="doing", due=d(0), priority=1, est_min=60, tags="resume", created=_dt(today, 8))
    store.add_manual(resume, 25, today)
    mock = store.add_task("Practise SQL interview questions", job, due=d(1), est_min=45, tags="interview", created=_dt(today, 4))
    wait = store.add_task("Hear back from recruiter at Contoso", job, status="waiting", tags="followup", created=_dt(today, 16))
    store._x("UPDATE tasks SET updated=? WHERE id=?", (_dt(today, 9).isoformat(timespec="seconds"), wait))
    readmes = store.add_task("Write README for each project", site, status="doing", due=d(3), est_min=120, tags="writing", created=_dt(today, 5))
    deploy = store.add_task("Deploy the portfolio site", site, due=d(5), priority=1, est_min=45, blocked_by=[readmes], created=_dt(today, 5))
    store.add_task("Add a contact form", site, due=d(12), priority=3, est_min=60, blocked_by=[deploy], created=_dt(today, 3))
    stale = store.add_task("Redesign the logo", site, priority=3, tags="design", created=_dt(today, 40))
    store._x("UPDATE tasks SET updated=? WHERE id=?", (_dt(today, 25).isoformat(timespec="seconds"), stale))
    store.add_task("Water the plants", home, due=today, recur_rule="every:3:d", est_min=10, tags="chores", created=_dt(today, 12))
    store.add_task("Pay rent", home, due=d(4), recur_rule="monthly", priority=1, est_min=10, tags="money", created=_dt(today, 25))
    store.add_task("Weekly review", home, due=d(3), recur_rule="weekly:fri", est_min=30, created=_dt(today, 20))
    store.add_task("Renew passport", home, due=d(-3), priority=2, est_min=60, tags="admin", created=_dt(today, 14))
    store.add_task("Look into a SQL course", None, created=_dt(today, 1))
    store.add_task("Idea: a data blog", None, created=_dt(today, 0, 8))
    return len(store.tasks())
