import inspect
import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st

from core import export, llm, logic, parser, recur, review, sample, stats
from core.store import STATUSES, BlockedError, TaskStore

# Streamlit 1.50+ replaced use_container_width with width="stretch"; support both.
STRETCH = {"width": "stretch"} if "width" in inspect.signature(st.button).parameters else {"use_container_width": True}
st.set_page_config(page_title="AI Task Manager", page_icon="✅", layout="wide")
DB_PATH = Path(os.environ.get("TASKS_DB", Path(__file__).parent / "data" / "tasks.db"))
store = TaskStore(DB_PATH)
TODAY = date.today()
ss = st.session_state
for k, v in {"flash": "", "qa": "", "wip_limit": 3, "review_ai": None, "restore_sig": None}.items():
    ss.setdefault(k, v)
PRI_ICON = {1: "🔴", 2: "🟠", 3: "⚪"}
STATUS_LABEL = {"inbox": "Inbox", "todo": "To do", "doing": "Doing", "waiting": "Waiting", "done": "Done"}


# ---------- helpers ----------
def line(t: dict, index: dict, projects: dict) -> str:
    bits = [PRI_ICON[t["priority"]], f"**{t['title']}**"]
    if logic.is_blocked(t, index):
        bits.append("🔒")
    if logic.is_deferred(t, TODAY):
        bits.append(f"⏳ starts {t['start']}")
    if t["recur"]:
        bits.append("🔁")
    if t["project_id"] in projects:
        bits.append(f"· {projects[t['project_id']]['name']}")
    if t["due"]:
        bits.append(f"· 📅 {logic.due_label(t, TODAY)}")
    if t["tags"]:
        bits.append("· " + " ".join(f"#{x}" for x in t["tags"].split(",")))
    return " ".join(bits)


def project_id_for(name: str) -> int | None:
    return store.add_project(name) if name and name.strip() and name != "(none)" else None


# ---------- callbacks ----------
def capture_cb():
    text = ss.qa.strip()
    if not text:
        return
    p = parser.parse_quick_add(text, TODAY)
    pid = project_id_for(p["project"])
    store.add_task(p["title"], pid, None, "", None, p["priority"], p["due"], None, p["est_min"], p["tags"], recur_rule=p["recur"])
    ss.qa = ""
    ss.flash = f"Added: {p['title']}" + (" (in your inbox)" if not pid and not p["due"] else "")


def done_cb(tid):
    r = store.complete(tid)
    nxt = store.get_task(r["next"]) if r["next"] else None
    ss.flash = "Done! 🎉" + (f" Next one is due {nxt['due']}." if nxt else "")


def move_cb(tid, direction):
    t = store.get_task(tid)
    target = logic.move_target(t["status"], direction)
    if not target:
        return
    try:
        r = store.set_status(tid, target)
        if r["next"]:
            ss.flash = f"Done! Next occurrence created for {store.get_task(r['next'])['due']}."
        elif target == "doing" and logic.wip(store.tasks(), ss.wip_limit)["over"]:
            ss.flash = f"Heads up: you now have more than {ss.wip_limit} tasks in progress. Finish something first."
    except BlockedError as e:
        ss.flash = f"Can't start yet. {e}"


def timer_cb(tid):
    store.start_timer(tid)
    t = store.get_task(tid)
    if t["status"] in ("inbox", "todo", "waiting"):
        try:
            store.set_status(tid, "doing")
        except BlockedError:
            pass
    ss.flash = f"Timer started on: {t['title']}"


def stop_timer_cb():
    run = store.running()
    mins = store.stop_timer()
    ss.flash = f"Logged {mins} min on {store.get_task(run['task_id'])['title']}." if run else ""


def trash_cb(tid):
    store.trash(tid)
    ss.flash = "Moved to trash. You can restore it from the sidebar."


def inbox_cb(tid):
    name = ss.get(f"ibp_{tid}", "(none)")
    store.update_task(tid, project_id=project_id_for(name), status="todo")
    ss.flash = "Moved to To do."


def update_task_cb(tid):
    try:
        rule_text = (ss.get(f"d_recur_{tid}") or "").strip()
        rule = recur.normalize(rule_text) or recur.parse_phrase(rule_text)[0] if rule_text else None
        if rule_text and not rule:
            ss.flash = "I did not understand that repeat rule. Try 'every monday' or 'every 2 weeks'."
            return
        pname = ss.get(f"d_project_{tid}", "(none)")
        store.update_task(tid, title=ss[f"d_title_{tid}"], notes=ss[f"d_notes_{tid}"], project_id=project_id_for(pname), priority=ss[f"d_pri_{tid}"],
                          due=ss[f"d_due_{tid}"] if ss.get(f"d_hasdue_{tid}") else None, start=ss[f"d_start_{tid}"] if ss.get(f"d_hasstart_{tid}") else None,
                          est_min=ss[f"d_est_{tid}"] or None, tags=ss[f"d_tags_{tid}"], recur=rule, blocked_by=ss.get(f"d_block_{tid}", []))
        status = ss[f"d_status_{tid}"]
        if status != store.get_task(tid)["status"]:
            store.set_status(tid, status)
        ss.flash = "Saved."
    except (ValueError, BlockedError) as e:
        ss.flash = str(e)


def add_sub_cb(tid):
    title = ss.get(f"d_sub_{tid}", "").strip()
    if title:
        try:
            store.add_task(title, None, tid)
            ss[f"d_sub_{tid}"] = ""
        except ValueError as e:
            ss.flash = str(e)


def breakdown_cb(tid):
    t = store.get_task(tid)
    subs = None
    if ss.get("use_ai"):
        try:
            subs = llm.break_down(t["title"], t["est_min"], ss.get("model", "llama3.2"), ss.get("host"))
        except Exception as e:
            ss.flash = f"AI unavailable ({e}). Used the template. "
    subs = subs or llm.template_subtasks(t["title"], t["est_min"])
    for s in subs:
        store.add_task(s["title"], None, tid, est_min=s["est_min"])
    ss.flash = (ss.flash or "") + f"Added {len(subs)} subtasks."


def manual_time_cb(tid):
    try:
        store.add_manual(tid, int(ss[f"d_min_{tid}"]), ss.get(f"d_minday_{tid}", TODAY))
        ss.flash = "Time logged."
    except ValueError as e:
        ss.flash = str(e)


def add_project_cb():
    try:
        store.add_project(ss.np_name, ss.np_notes)
        ss.np_name = ss.np_notes = ""
        ss.flash = "Project added."
    except ValueError as e:
        ss.flash = str(e)


def archive_project_cb(pid, archive=True):
    store.update_project(pid, status="archived" if archive else "active")


def reschedule_overdue_cb(days):
    n = 0
    for t in logic.smart_list("overdue", store.tasks(), TODAY):
        store.update_task(t["id"], due=TODAY + timedelta(days=days))
        n += 1
    ss.flash = f"Rescheduled {n} task(s)."


def stale_to_inbox_cb():
    rv = review.weekly_review(store.tasks(), store.projects(), store.entries(), TODAY)
    for t in rv["stale"]:
        store.set_status(t["id"], "inbox")
    ss.flash = f"Moved {len(rv['stale'])} stale task(s) back to the inbox to re-decide."


def archive_finished_cb():
    rv = review.weekly_review(store.tasks(), store.projects(), store.entries(), TODAY)
    for p in rv["finished"]:
        store.update_project(p["id"], status="archived")
    ss.flash = f"Archived {len(rv['finished'])} finished project(s)."


def review_ai_cb(facts):
    try:
        ss.review_ai = llm.review_summary(facts, ss.get("model", "llama3.2"), ss.get("host"))
    except Exception as e:
        ss.flash = f"AI unavailable ({e}). Showing the offline review."


def restore_cb():
    up = ss.get("backup_file")
    if up is None:
        return
    try:
        store.restore_backup(json.loads(up.getvalue().decode("utf-8")))
        ss.flash = "Backup restored."
    except (ValueError, UnicodeDecodeError) as e:
        ss.flash = f"Could not restore: {e}"


def import_cb():
    up = ss.get("p5_file")
    if up is None:
        return
    try:
        r = export.import_p5_csv(up.getvalue().decode("utf-8-sig"), store)
        ss.flash = f"Imported {r['added']} task(s), skipped {r['skipped']}."
    except ValueError as e:
        ss.flash = str(e)


def sample_cb():
    n = sample.load_sample(store, TODAY)
    ss.flash = f"Loaded {n} sample tasks." if n else "Sample data only loads into an empty workspace."


def reset_cb():
    store.reset()
    ss.flash = "Everything deleted."


# ---------- sidebar ----------
with st.sidebar:
    st.header("⚙️ Settings")
    st.slider("Work-in-progress limit", 1, 8, key="wip_limit", help="A soft limit on how many tasks you have in Doing at once.")
    host = st.text_input("Ollama host", value="http://localhost:11434", key="host")
    installed = llm.list_models(host)
    if installed:
        st.selectbox("Model", installed, key="model")
        st.checkbox("Use AI features", value=True, key="use_ai")
    else:
        ss["use_ai"] = False
        st.caption("Ollama not detected. Everything works offline; AI only adds smarter breakdowns and summaries.")
    run = store.running()
    if run:
        t = store.get_task(run["task_id"])
        st.info(f"⏱ Timer running on **{t['title']}** since {run['start'][11:16]}")
        st.button("⏹ Stop timer", on_click=stop_timer_cb, **STRETCH)
    st.divider()
    st.button("Load sample data", on_click=sample_cb, **STRETCH)
    with st.expander("💾 Backup, import and export"):
        all_t, all_p = store.tasks(), store.projects(None)
        st.download_button("Backup everything (.json)", export.backup_json(store), "tasks_backup.json", "application/json", **STRETCH)
        st.file_uploader("Restore a backup", type="json", key="backup_file", on_change=restore_cb)
        st.download_button("Export tasks (.csv)", export.tasks_csv(all_t, all_p), "tasks.csv", "text/csv", **STRETCH)
        st.download_button("Due dates (.ics)", export.due_ics(all_t), "due_dates.ics", "text/calendar", **STRETCH)
        st.file_uploader("Import tasks.csv from the AI Productivity Manager", type="csv", key="p5_file", on_change=import_cb)
    trash = store.trashed()
    with st.expander(f"🗑 Trash ({len(trash)})"):
        for t in trash[:10]:
            c1, c2, c3 = st.columns([4, 1, 1])
            c1.write(t["title"])
            c2.button("↩", key=f"rs_{t['id']}", on_click=store.restore_task, args=(t["id"],), help="Restore")
            c3.button("✕", key=f"pg_{t['id']}", on_click=store.purge, args=(t["id"],), help="Delete forever")
        if trash:
            st.button("Empty trash", on_click=store.empty_trash)
    with st.expander("Danger zone"):
        st.button("Delete ALL data", on_click=reset_cb)
    st.caption(f"Stored locally in {DB_PATH.name}.")

st.title("✅ AI Task Manager")
if ss.flash:
    st.toast(ss.flash)
    ss.flash = ""

tasks = store.tasks()
projects_all = store.projects(None)
projects_active = store.projects("active")
pmap = {p["id"]: p for p in projects_all}
index = logic.by_id(tasks)
t_today, t_board, t_tasks, t_proj, t_review, t_ins = st.tabs(["📥 Today & inbox", "🗂️ Board", "📋 Tasks", "📁 Projects", "🔁 Weekly review", "📊 Insights"])

# ---------- today ----------
with t_today:
    st.text_input("Quick capture", key="qa", on_change=capture_cb,
                  placeholder="Send invoices every month +Admin #money p1 30m tomorrow   (press Enter)")
    if ss.qa.strip():
        p = parser.parse_quick_add(ss.qa, TODAY)
        st.caption(f"Preview → **{p['title']}** · project: {p['project'] or '-'} · due: {p['due'] or '-'} · {p['est_min'] or '-'} min · repeats: {recur.describe(p['recur']) or '-'} · tags: {', '.join(p['tags']) or '-'}")
    else:
        st.caption("Understands: +project, #tag, p1-p3, 30m / 2h, tomorrow / friday / 12 nov, every day / every monday / every 2 weeks / monthly.")
    inbox, today_l, overdue, upcoming = (logic.smart_list(n, tasks, TODAY) for n in ("inbox", "today", "overdue", "upcoming"))
    w = logic.wip(tasks, ss.wip_limit)
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Inbox", len(inbox))
    m2.metric("Due today or earlier", len(today_l))
    m3.metric("Overdue", len(overdue))
    m4.metric("In progress", f"{w['count']}/{w['limit']}", delta="over limit" if w["over"] else None, delta_color="inverse")
    st.subheader("Today")
    if not tasks:
        st.info("Your workspace is empty. Capture a task above, or click **Load sample data** in the sidebar.")
    elif not today_l:
        st.success("Nothing due today. Pick something from your board or enjoy the space.")
    for t in today_l:
        c1, c2, c3 = st.columns([8, 1, 1])
        c1.markdown(line(t, index, pmap))
        c2.button("✔", key=f"td_{t['id']}", on_click=done_cb, args=(t["id"],), help="Mark done")
        c3.button("▶", key=f"tt_{t['id']}", on_click=timer_cb, args=(t["id"],), help="Start timer")
    if inbox:
        st.subheader("Inbox: decide what each item is")
        names = ["(none)"] + [p["name"] for p in projects_active]
        for t in inbox:
            c1, c2, c3, c4 = st.columns([5, 3, 1, 1])
            c1.markdown(line(t, index, pmap))
            c2.selectbox("Project", names, key=f"ibp_{t['id']}", label_visibility="collapsed")
            c3.button("→ To do", key=f"ib_{t['id']}", on_click=inbox_cb, args=(t["id"],))
            c4.button("🗑", key=f"ibt_{t['id']}", on_click=trash_cb, args=(t["id"],))
    if upcoming:
        st.subheader("Coming up (next 7 days)")
        st.dataframe(pd.DataFrame([{"Due": t["due"], "Task": t["title"], "Project": pmap.get(t["project_id"], {}).get("name", ""), "Priority": logic.PRIORITY_NAME[t["priority"]],
                                    "Repeats": recur.describe(t["recur"])} for t in sorted(upcoming, key=lambda t: t["due"])]), hide_index=True, **STRETCH)

# ---------- board ----------
with t_board:
    f1, f2 = st.columns(2)
    pf = f1.selectbox("Project", ["All projects"] + [p["name"] for p in projects_active], key="board_project")
    all_tags = sorted({x for t in tasks for x in t["tags"].split(",") if x})
    tf = f2.selectbox("Tag", ["All tags"] + all_tags, key="board_tag")
    visible = [t for t in tasks if not t["parent_id"] and (pf == "All projects" or pmap.get(t["project_id"], {}).get("name") == pf) and (tf == "All tags" or tf in t["tags"].split(","))]
    recent_done = {t["id"] for t in logic.smart_list("done_recent", tasks, TODAY)}
    cols = st.columns(4)
    for col, status in zip(cols, logic.BOARD):
        items = [t for t in visible if t["status"] == status and (status != "done" or t["id"] in recent_done)]
        items.sort(key=lambda t: -logic.score(t, TODAY, index))
        with col:
            head = f"{STATUS_LABEL[status]} ({len(items)})" + (" ⚠️" if status == "doing" and w["over"] else "")
            st.markdown(f"#### {head}")
            if status == "doing" and w["over"]:
                st.caption(f"Over your limit of {ss.wip_limit}. Finish something first.")
            for t in items[:12]:
                with st.container(border=True):
                    subs = [s for s in tasks if s["parent_id"] == t["id"]]
                    st.markdown(line(t, index, pmap))
                    if subs:
                        done_n = sum(1 for s in subs if s["status"] == "done")
                        st.progress(done_n / len(subs), text=f"{done_n}/{len(subs)} subtasks")
                    b = st.columns(4)
                    b[0].button("◀", key=f"bl_{t['id']}", on_click=move_cb, args=(t["id"], -1), disabled=status == "todo" and False)
                    b[1].button("▶", key=f"br_{t['id']}", on_click=move_cb, args=(t["id"], 1), disabled=status == "done")
                    if status != "done":
                        b[2].button("⏱", key=f"bt_{t['id']}", on_click=timer_cb, args=(t["id"],), help="Start timer")
                        b[3].button("✔", key=f"bd_{t['id']}", on_click=done_cb, args=(t["id"],), help="Done")
            if len(items) > 12:
                st.caption(f"+{len(items) - 12} more (see the Tasks tab)")

# ---------- tasks ----------
with t_tasks:
    f1, f2, f3, f4 = st.columns([2, 2, 2, 3])
    lists = {"All open": None, "Today": "today", "Overdue": "overdue", "Upcoming (7 days)": "upcoming", "No date": "no_date", "Waiting": "waiting", "Deferred": "deferred",
             "Blocked": "blocked", "Inbox": "inbox", "Done (last 7 days)": "done_recent"}
    lname = f1.selectbox("Show", list(lists), key="list_pick")
    pf2 = f2.selectbox("Project ", ["All projects"] + [p["name"] for p in projects_all], key="list_project")
    pri_f = f3.multiselect("Priority", [1, 2, 3], default=[1, 2, 3], format_func=lambda i: logic.PRIORITY_NAME[i], key="list_pri")
    q = f4.text_input("Search", key="list_q", placeholder="title, notes or #tag")
    pool = [t for t in tasks if t["status"] != "done"] if lists[lname] is None else logic.smart_list(lists[lname], tasks, TODAY)
    pool = [t for t in pool if t["priority"] in pri_f and (pf2 == "All projects" or pmap.get(t["project_id"], {}).get("name") == pf2)
            and (not q or q.lower().lstrip("#") in f"{t['title']} {t['notes']} {t['tags']}".lower())]
    if pool:
        st.dataframe(pd.DataFrame([{"": PRI_ICON[t["priority"]], "Task": t["title"], "Project": pmap.get(t["project_id"], {}).get("name", ""), "Status": STATUS_LABEL[t["status"]],
                                    "Due": t["due"] or "", "Est (min)": t["est_min"] or None, "Tracked (min)": store.tracked_minutes(t["id"]) or None,
                                    "Repeats": recur.describe(t["recur"]), "Blocked": "🔒" if logic.is_blocked(t, index) else "", "Tags": t["tags"]} for t in pool]),
                     hide_index=True, **STRETCH)
    else:
        st.info("No tasks match.")
    st.divider()
    cands = [t["id"] for t in sorted(tasks, key=lambda t: (t["status"] == "done", -logic.score(t, TODAY, index), t["id"]))]
    if cands:
        tid = st.selectbox("Open a task", cands, format_func=lambda i: f"{index[i]['title']}  ({STATUS_LABEL[index[i]['status']]})", key="open_task")
        t = index[tid]
        st.subheader(t["title"])
        tracked = store.tracked_minutes(tid)
        k1, k2, k3 = st.columns(3)
        k1.metric("Status", STATUS_LABEL[t["status"]])
        k2.metric("Tracked", f"{tracked} min", delta=f"of {t['est_min']} est" if t["est_min"] else None, delta_color="off")
        k3.metric("Created", t["created"][:10])
        blockers = logic.open_blockers(t, index)
        if blockers:
            st.warning("🔒 Blocked by: " + ", ".join(b["title"] for b in blockers))
        with st.form(f"task_{tid}"):
            a, b = st.columns([3, 2])
            a.text_input("Title", value=t["title"], key=f"d_title_{tid}")
            names = ["(none)"] + [p["name"] for p in projects_active]
            cur_p = pmap.get(t["project_id"], {}).get("name", "(none)")
            if cur_p not in names:
                names.append(cur_p)
            b.selectbox("Project", names, index=names.index(cur_p), key=f"d_project_{tid}")
            st.text_area("Notes", value=t["notes"], key=f"d_notes_{tid}", height=80)
            c1, c2, c3 = st.columns(3)
            c1.selectbox("Status", STATUSES, index=STATUSES.index(t["status"]), format_func=STATUS_LABEL.get, key=f"d_status_{tid}")
            c2.selectbox("Priority", [1, 2, 3], index=t["priority"] - 1, format_func=logic.PRIORITY_NAME.get, key=f"d_pri_{tid}")
            c3.number_input("Estimate (min, 0 = none)", 0, 2000, t["est_min"] or 0, 5, key=f"d_est_{tid}")
            d1, d2, d3 = st.columns(3)
            d1.checkbox("Has a due date", value=bool(t["due"]), key=f"d_hasdue_{tid}")
            d1.date_input("Due", value=date.fromisoformat(t["due"]) if t["due"] else TODAY, key=f"d_due_{tid}")
            d2.checkbox("Hide until a start date", value=bool(t["start"]), key=f"d_hasstart_{tid}")
            d2.date_input("Start", value=date.fromisoformat(t["start"]) if t["start"] else TODAY, key=f"d_start_{tid}")
            d3.text_input("Repeats", value=recur.describe(t["recur"]), key=f"d_recur_{tid}", help="e.g. every monday, every 2 weeks, monthly, every! 3 days (after completion)")
            e1, e2 = st.columns(2)
            e1.text_input("Tags", value=t["tags"], key=f"d_tags_{tid}")
            others = [x["id"] for x in tasks if x["id"] != tid and x["status"] != "done"]
            e2.multiselect("Blocked by", others, default=[i for i in logic._ids(t["blocked_by"]) if i in others], format_func=lambda i: index[i]["title"], key=f"d_block_{tid}")
            st.form_submit_button("💾 Save", on_click=update_task_cb, args=(tid,), type="primary")
        x1, x2, x3, x4 = st.columns(4)
        x1.button("✔ Complete", key=f"dc_{tid}", on_click=done_cb, args=(tid,), disabled=t["status"] == "done")
        x2.button("↩ Reopen", key=f"dr_{tid}", on_click=move_cb, args=(tid, -1), disabled=t["status"] != "done")
        x3.button("⏱ Start timer", key=f"dt_{tid}", on_click=timer_cb, args=(tid,))
        x4.button("🗑 Trash", key=f"dx_{tid}", on_click=trash_cb, args=(tid,))
        subs = store.subtasks(tid)
        st.markdown("**Subtasks**")
        for s in subs:
            s1, s2 = st.columns([8, 1])
            s1.write(("✅ " if s["status"] == "done" else "⬜ ") + s["title"] + (f" ({s['est_min']} min)" if s["est_min"] else ""))
            if s["status"] != "done":
                s2.button("✔", key=f"sd_{s['id']}", on_click=done_cb, args=(s["id"],))
        if not t["parent_id"]:
            a1, a2 = st.columns([4, 2])
            a1.text_input("Add a subtask", key=f"d_sub_{tid}", on_change=add_sub_cb, args=(tid,), label_visibility="collapsed", placeholder="Add a subtask and press Enter")
            a2.button("✂️ Break down" + (" (AI)" if ss.get("use_ai") else ""), key=f"bk_{tid}", on_click=breakdown_cb, args=(tid,))
        st.markdown("**Log time**")
        l1, l2, l3 = st.columns([1, 1, 1])
        l1.number_input("Minutes", 5, 600, 30, 5, key=f"d_min_{tid}")
        l2.date_input("Day", value=TODAY, key=f"d_minday_{tid}")
        l3.button("Add", key=f"ml_{tid}", on_click=manual_time_cb, args=(tid,))

# ---------- projects ----------
with t_proj:
    with st.expander("➕ New project"):
        st.text_input("Name", key="np_name")
        st.text_area("Notes", key="np_notes", height=70)
        st.button("Create project", on_click=add_project_cb, type="primary")
    if not projects_all:
        st.info("No projects yet. Use +ProjectName when capturing a task, or create one above.")
    for p in projects_all:
        pt = [t for t in tasks if t["project_id"] == p["id"]]
        prog = logic.project_progress(pt)
        nxt = logic.next_action(pt, TODAY, index)
        mins = sum(store.tracked_minutes(t["id"]) for t in pt)
        with st.container(border=True):
            h1, h2 = st.columns([5, 1])
            h1.markdown(f"### {p['name']}" + ("  *(archived)*" if p["status"] == "archived" else ""))
            h2.button("Restore" if p["status"] == "archived" else "Archive", key=f"pa_{p['id']}", on_click=archive_project_cb, args=(p["id"], p["status"] == "active"))
            st.progress(prog["pct"] / 100, text=f"{prog['pct']}% · {prog['done']} of {prog['total']} tasks done · {mins // 60}h {mins % 60}m tracked")
            st.write(("**Next action:** " + nxt["title"]) if nxt else ("✅ Nothing left to do." if prog["total"] and not prog["open"] else "⚠️ No next action available: add a task or unblock one."))
            st.download_button("📝 Project report (.md)", export.project_md(p, tasks, store.entries(), TODAY), f"{p['name'].replace(' ', '_')}.md", "text/markdown", key=f"pm_{p['id']}")

# ---------- weekly review ----------
with t_review:
    rv = review.weekly_review(tasks, projects_active, store.entries(), TODAY)
    st.write("A weekly review keeps the system trustworthy. Work through the list, then you're done.")
    for tip in rv["tips"]:
        st.write(f"- {tip}")
    k1, k2, k3 = st.columns(3)
    k1.metric("Finished this week", len(rv["done_week"]))
    k2.metric("Time tracked", f"{rv['minutes_week'] // 60}h {rv['minutes_week'] % 60}m")
    k3.metric("Open tasks", sum(1 for t in tasks if t["status"] != "done"))
    for title, key in (("📥 Inbox", "inbox"), ("⚠️ Overdue", "overdue"), ("🕸 Stale (untouched 14+ days)", "stale"), ("⏳ Waiting for a long time", "waiting_old")):
        if rv[key]:
            with st.expander(f"{title} ({len(rv[key])})", expanded=key in ("overdue", "inbox")):
                for t in rv[key]:
                    st.write(f"- {line(t, index, pmap)}")
                if key == "overdue":
                    r1, r2, _ = st.columns([1, 1, 3])
                    r1.button("Move all to today", on_click=reschedule_overdue_cb, args=(0,))
                    r2.button("Move all to next week", on_click=reschedule_overdue_cb, args=(7,))
                if key == "stale":
                    st.button("Send back to the inbox to re-decide", on_click=stale_to_inbox_cb)
    if rv["no_next"]:
        with st.expander(f"📁 Projects without a next action ({len(rv['no_next'])})", expanded=True):
            for p in rv["no_next"]:
                st.write(f"- {p['name']}")
    if rv["finished"]:
        with st.expander(f"🏁 Finished projects ({len(rv['finished'])})", expanded=True):
            for p in rv["finished"]:
                st.write(f"- {p['name']}")
            st.button("Archive them", on_click=archive_finished_cb)
    if ss.get("use_ai"):
        facts = (f"Finished this week: {', '.join(t['title'] for t in rv['done_week']) or 'nothing'}. Overdue: {len(rv['overdue'])}. Inbox: {len(rv['inbox'])}. "
                 f"Stale: {len(rv['stale'])}. Time tracked: {rv['minutes_week']} minutes. Observations: {' '.join(rv['tips'])}")
        st.button("✨ Summarise my week with AI", on_click=review_ai_cb, args=(facts,))
        if ss.review_ai and ss.review_ai["summary"]:
            st.info(ss.review_ai["summary"])
            for x in ss.review_ai["focus"]:
                st.write(f"🎯 {x}")

# ---------- insights ----------
with t_ins:
    done_all = [t for t in tasks if t["status"] == "done"]
    if not done_all:
        st.info("Finish a few tasks and your flow metrics appear here. Try **Load sample data**.")
    else:
        mins = {t["id"]: store.tracked_minutes(t["id"]) for t in tasks}
        cs, acc = stats.cycle_summary(tasks), stats.estimate_accuracy(tasks, mins)
        thr = stats.throughput(tasks, TODAY)
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Finished (last 4 weeks)", sum(n for _, n in thr[-4:]))
        m2.metric("Typical time to finish", f"{cs['median']} days" if cs else "n/a", help="Median days from creation to done")
        m3.metric("Estimate accuracy", f"{acc}x" if acc else "n/a", help="Tracked ÷ estimated. Above 1.0 means tasks take longer than planned.")
        m4.metric("Tracked this week", f"{sum(e['minutes'] or 0 for e in store.entries(since=TODAY - timedelta(days=6))) // 60} h")
        if acc and acc > 1.15:
            st.info(f"Your tasks take about {round((acc - 1) * 100)}% longer than you estimate. Add a buffer when planning.")
        l, r = st.columns(2)
        with l:
            st.markdown("**Tasks finished per week**")
            st.bar_chart(pd.Series(dict(thr), name="finished"))
        with r:
            st.markdown("**Time by project (minutes)**")
            tp = stats.time_by_project(tasks, store.entries(), projects_all)
            if tp:
                st.bar_chart(pd.Series(tp, name="minutes"))
        sel = st.selectbox("Burn-up chart for", [p["id"] for p in projects_all], format_func=lambda i: pmap[i]["name"], key="burn_project") if projects_all else None
        if sel:
            bu = stats.burnup([t for t in tasks if t["project_id"] == sel], TODAY)
            st.markdown("**Scope vs finished (cumulative)**")
            st.line_chart(pd.DataFrame(bu).set_index("week")[["scope", "done"]])
