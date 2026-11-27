from datetime import date, timedelta
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from core import llm
from core.store import TaskStore

APP = str(Path(__file__).resolve().parent.parent / "app.py")
TODAY = date.today()


@pytest.fixture
def at(monkeypatch, tmp_path):
    monkeypatch.setenv("TASKS_DB", str(tmp_path / "t.db"))
    monkeypatch.setattr(llm, "list_models", lambda host=None: [])
    app = AppTest.from_file(APP, default_timeout=90).run()
    app.store = TaskStore(tmp_path / "t.db")
    return app


def _btn(app, key, sidebar=False):
    pool = app.sidebar.button if sidebar else app.button
    return [b for b in pool if b.key == key][0]


def _label(app, label, sidebar=False):
    pool = app.sidebar.button if sidebar else app.button
    return [b for b in pool if b.label == label][0]


def _loaded(app):
    _label(app, "Load sample data", sidebar=True).click().run()
    assert not app.exception
    return app


def _tid(app, title):
    return next(t["id"] for t in app.store.tasks(include_trashed=True) if t["title"] == title)


def _metrics(app):
    return {m.label: m.value for m in app.metric}


def test_empty_state(at):
    assert not at.exception and any("workspace is empty" in i.value for i in at.info)


def test_capture_parses_natural_language_and_creates_the_project(at):
    at.text_input(key="qa").set_value("Send invoices every month +Admin #money p1 30m tomorrow").run()
    [t] = at.store.tasks()
    assert (t["title"], t["priority"], t["est_min"], t["tags"], t["recur"], t["status"]) == ("Send invoices", 1, 30, "money", "monthly", "todo")
    assert t["due"] == (TODAY + timedelta(days=1)).isoformat() and at.store.projects()[0]["name"] == "Admin" and at.text_input(key="qa").value == ""


def test_loose_capture_lands_in_the_inbox(at):
    at.text_input(key="qa").set_value("Look into a Rust course").run()
    assert [t["status"] for t in at.store.tasks()] == ["inbox"] and _metrics(at)["Inbox"] == "1"


def test_sample_dashboard(at):
    _loaded(at)
    m = _metrics(at)
    assert (m["Inbox"], m["Due today or earlier"], m["Overdue"], m["In progress"]) == ("2", "3", "1", "2/3")
    _label(at, "Load sample data", sidebar=True).click().run()
    assert len(at.store.tasks()) == 29  # loading again never duplicates


def test_finishing_a_recurring_task_creates_the_next_one(at):
    _loaded(at)
    tid = _tid(at, "Water the plants")
    _btn(at, f"td_{tid}").click().run()
    assert not at.exception and at.store.get_task(tid)["status"] == "done"
    nxt = [t for t in at.store.tasks() if t["title"] == "Water the plants" and t["status"] == "todo"]
    assert len(nxt) == 1 and nxt[0]["due"] == (TODAY + timedelta(days=3)).isoformat()


def test_board_blocks_tasks_and_warns_when_over_the_wip_limit(at):
    _loaded(at)
    deploy = _tid(at, "Deploy the portfolio site")
    _btn(at, f"br_{deploy}").click().run()
    assert at.store.get_task(deploy)["status"] == "todo" and not at.exception  # blocked by the README task
    for title in ("Practise SQL interview questions", "Renew passport"):
        _btn(at, f"br_{_tid(at, title)}").click().run()
    assert _metrics(at)["In progress"] == "4/3" and any("Over your limit" in c.value for c in at.caption)
    _btn(at, f"br_{_tid(at, 'Renew passport')}").click().run()  # doing -> waiting
    assert at.store.get_task(_tid(at, "Renew passport"))["status"] == "waiting" and _metrics(at)["In progress"] == "3/3"


def test_inbox_item_gets_a_project_and_moves_to_todo(at):
    _loaded(at)
    tid = _tid(at, "Look into a SQL course")
    at.selectbox(key=f"ibp_{tid}").set_value("Job search").run()
    _btn(at, f"ib_{tid}").click().run()
    t = at.store.get_task(tid)
    assert t["status"] == "todo" and t["project_id"] == at.store.project_by_name("Job search")["id"] and _metrics(at)["Inbox"] == "1"


def test_edit_a_task_in_the_detail_form(at):
    _loaded(at)
    tid = _tid(at, "Pay rent")
    at.selectbox(key="open_task").set_value(tid).run()
    at.text_input(key=f"d_title_{tid}").set_value("Pay rent online")
    at.text_input(key=f"d_recur_{tid}").set_value("every 2 weeks")
    at.number_input(key=f"d_est_{tid}").set_value(20)
    at.text_input(key=f"d_tags_{tid}").set_value("Money, Home")
    [b for b in at.button if b.label == "💾 Save"][0].click().run()
    t = at.store.get_task(tid)
    assert not at.exception and (t["title"], t["recur"], t["est_min"], t["tags"]) == ("Pay rent online", "every:2:w", 20, "money,home")
    at.text_input(key=f"d_recur_{tid}").set_value("whenever I feel like it")
    [b for b in at.button if b.label == "💾 Save"][0].click().run()
    assert at.store.get_task(tid)["recur"] == "every:2:w"  # an unreadable rule never overwrites a good one


def test_dependency_cycles_are_rejected_in_the_form(at):
    _loaded(at)
    readmes, deploy = _tid(at, "Write README for each project"), _tid(at, "Deploy the portfolio site")
    at.selectbox(key="open_task").set_value(readmes).run()
    at.multiselect(key=f"d_block_{readmes}").set_value([deploy])
    [b for b in at.button if b.label == "💾 Save"][0].click().run()
    assert at.store.get_task(readmes)["blocked_by"] == "" and not at.exception  # deploy already waits for the READMEs


def test_subtasks_breakdown_and_time_logging(at):
    _loaded(at)
    tid = _tid(at, "Practise SQL interview questions")
    at.selectbox(key="open_task").set_value(tid).run()
    at.text_input(key=f"d_sub_{tid}").set_value("Window functions").run()
    assert [s["title"] for s in at.store.subtasks(tid)] == ["Window functions"]
    _btn(at, f"bk_{tid}").click().run()
    assert len(at.store.subtasks(tid)) == 4 and not at.exception
    at.number_input(key=f"d_min_{tid}").set_value(40)
    _btn(at, f"ml_{tid}").click().run()
    assert at.store.tracked_minutes(tid) == 40


def test_timer_start_stop_from_today_list(at):
    _loaded(at)
    tid = _tid(at, "Renew passport")
    _btn(at, f"tt_{tid}").click().run()
    assert at.store.running()["task_id"] == tid and at.store.get_task(tid)["status"] == "doing"
    assert any("Timer running" in i.value for i in at.sidebar.info)
    _label(at, "⏹ Stop timer", sidebar=True).click().run()
    assert at.store.running() is None and not at.exception


def test_trash_and_restore(at):
    _loaded(at)
    tid = _tid(at, "Idea: a data blog")
    _btn(at, f"ibt_{tid}").click().run()
    assert at.store.get_task(tid)["trashed"] == 1 and _metrics(at)["Inbox"] == "1"
    _btn(at, f"rs_{tid}", sidebar=True).click().run()
    assert at.store.get_task(tid)["trashed"] == 0 and _metrics(at)["Inbox"] == "2"


def test_weekly_review_reschedules_overdue_work(at):
    _loaded(at)
    _label(at, "Move all to next week").click().run()
    t = at.store.get_task(_tid(at, "Renew passport"))
    assert not at.exception and t["due"] == (TODAY + timedelta(days=7)).isoformat() and _metrics(at)["Overdue"] == "0"


def test_projects_can_be_created_and_archived(at):
    at.text_input(key="np_name").set_value("Side hustle").run()
    _label(at, "Create project").click().run()
    assert [p["name"] for p in at.store.projects()] == ["Side hustle"]
    pid = at.store.projects()[0]["id"]
    _btn(at, f"pa_{pid}").click().run()
    assert at.store.projects() == [] and len(at.store.projects(None)) == 1 and not at.exception
    _label(at, "Load sample data", sidebar=True).click().run()
    assert len(at.store.tasks()) == 0  # sample data only loads into an empty workspace


def test_insights_tab_on_sample_data(at):
    _loaded(at)
    from core import stats
    m = _metrics(at)
    expected = sum(n for _, n in stats.throughput(at.store.tasks(), TODAY)[-4:])  # depends on the weekday, so compute it
    assert m["Finished (last 4 weeks)"] == str(expected) and expected >= 5 and m["Typical time to finish"].endswith("days") and m["Estimate accuracy"].endswith("x")


def test_ai_failure_falls_back_to_the_template_breakdown(monkeypatch, tmp_path):
    monkeypatch.setenv("TASKS_DB", str(tmp_path / "t.db"))
    monkeypatch.setattr(llm, "list_models", lambda host=None: ["m:latest"])

    def boom(*a, **k):
        raise ConnectionError("down")
    monkeypatch.setattr(llm, "break_down", boom)
    monkeypatch.setattr(llm, "review_summary", boom)
    app = AppTest.from_file(APP, default_timeout=90).run()
    store = TaskStore(tmp_path / "t.db")
    tid = store.add_task("Write the report", due=TODAY, est_min=100)
    app.run()
    app.selectbox(key="open_task").set_value(tid).run()
    _btn(app, f"bk_{tid}").click().run()
    assert not app.exception and len(store.subtasks(tid)) == 3 and sum(s["est_min"] for s in store.subtasks(tid)) == 100
