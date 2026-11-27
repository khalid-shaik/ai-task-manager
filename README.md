# ✅ AI Task Manager

**Project 11 of 60 AI agents.** A personal task system built for the long run: **projects, subtasks, recurring tasks, dependencies, a Kanban board, time tracking and a weekly review.** It is the longer-term partner to the AI Productivity Manager (Project 5), which plans a single day in time blocks. Use Project 5 for "what do I do today?" and this one for "what is on my plate and is it moving?".

Everything runs locally and **works offline**. Ollama only adds smarter task breakdowns and a written weekly summary.

## Features
- **Quick capture in plain English:** `Send invoices every month +Admin #money p1 30m tomorrow` becomes a task with project, tag, priority, estimate, due date and a repeat rule. Items with no project or date wait in your **inbox**
- **Today & inbox:** what is due now, an inbox to triage (choose a project and move it to To do) and what is coming up in the next 7 days
- **Kanban board:** To do, Doing, Waiting, Done, with move buttons, a soft **work-in-progress limit**, subtask progress and a timer on every card
- **Recurring tasks:** daily, weekdays, weekly, specific weekdays, every N days/weeks/months, monthly, yearly, and "every! 2 weeks" to count from when you finish. Finishing one creates the next, and a late task never leaves a pile of overdue copies
- **Subtasks and dependencies:** a task can be **blocked** until others are done (it cannot be started, and circular chains are rejected). Subtasks close with their parent and come back fresh on recurring tasks
- **Defer dates:** hide a task until its start date
- **Time tracking:** start and stop a timer, or log time by hand. Starting one timer stops the other
- **Projects:** progress, **next action** and tracked time for each, plus a Markdown report
- **Weekly review:** inbox, overdue, stale (untouched for 14+ days), long-waiting, projects with no next action and finished projects, with one-click fixes
- **Insights:** tasks finished per week, typical time to finish, estimate accuracy, time by project and a burn-up chart
- **Safety:** a trash with restore, full JSON backup and restore
- **Import and export:** CSV, `.ics` due dates, project reports, and import of the `tasks.csv` exported by Project 5

## Tech stack
Python · Streamlit · SQLite · pandas · Ollama (optional) · pytest · GitHub Actions

## Quick start
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
streamlit run app.py
```
Click **Load sample data** in the sidebar for a populated workspace. For AI features install Ollama and run `ollama pull llama3.2`.

## Capture syntax
| Type | Examples |
|---|---|
| Project | `+Portfolio`, `+"Job search"` |
| Tags | `#writing #money` |
| Priority | `p1` (high), `p2`, `p3`, `!high`, `urgent` |
| Estimate | `30m`, `2h`, `1h30m` |
| Due date | `today`, `tomorrow`, `friday`, `in 3 days`, `12 nov`, `2026-12-01` |
| Repeats | `every day`, `every weekday`, `every monday and thursday`, `every 2 weeks`, `monthly`, `every! 3 days` |

## A simple weekly rhythm
1. **Capture** everything into the quick-capture box all week
2. **Triage** the inbox once a day (30 seconds)
3. Keep **Doing** under your WIP limit and finish before starting
4. Do the **Weekly review** every Friday

## Project structure
```
app.py            Streamlit UI (6 tabs)
core/store.py     SQLite: projects, tasks, subtasks, dependencies, recurrence, timers, trash, backup
core/recur.py     recurrence rules and next-due calculation
core/parser.py    natural-language capture
core/logic.py     smart lists, blocking, scoring, project progress, WIP, board moves
core/review.py    weekly review
core/stats.py     throughput, cycle time, estimate accuracy, burn-up
core/export.py    CSV, Markdown, calendar, Project 5 import
core/llm.py       optional Ollama helpers (validated JSON)
core/sample.py    sample workspace
tests/            61 pytest unit and UI tests
data/             your database (git-ignored)
```

## Limits
- Tasks have one assignee: you. There is no sharing or sync between devices (use the backup file to move your data).
- Subtasks go one level deep.
- Due dates are dates, not times, and reminders come from the `.ics` export rather than notifications.

## Tests
```bash
pytest -q
```

## Roadmap
- [ ] Time-of-day due times and browser notifications
- [ ] Task templates (for example a "new project" checklist)
- [ ] Drag and drop on the board
