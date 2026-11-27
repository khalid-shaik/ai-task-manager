"""Optional local AI (Ollama): break tasks down and write a weekly review summary."""
import json
import re

import ollama

SYSTEM = "You are a calm, practical productivity coach. Use only the facts provided. Reply with a single valid JSON object only."


def parse_json(raw: str) -> dict:
    raw = raw.strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", raw, re.S)
        if not m:
            raise ValueError("Model did not return JSON.")
        return json.loads(m.group(0))


def list_models(host: str | None = None) -> list[str]:
    try:
        client = ollama.Client(host=host) if host else ollama.Client()
        resp = client.list()
        models = resp["models"] if isinstance(resp, dict) else resp.models
        return sorted((m["model"] if isinstance(m, dict) else m.model) for m in models)
    except Exception:
        return []


def _chat(prompt, model, host, temperature) -> dict:
    client = ollama.Client(host=host) if host else ollama.Client()
    resp = client.chat(model=model, messages=[{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}], format="json", options={"temperature": temperature})
    content = resp["message"]["content"] if isinstance(resp, dict) else resp.message.content
    return parse_json(content)


def normalize_subtasks(d: dict, limit: int = 8) -> list[dict]:
    out = []
    for it in d.get("subtasks") if isinstance(d.get("subtasks"), list) else []:
        if isinstance(it, dict) and str(it.get("title") or "").strip():
            try:
                mins = int(round(float(it.get("est_min", 30)) / 5) * 5)
            except (TypeError, ValueError):
                mins = 30
            out.append({"title": str(it["title"]).strip(), "est_min": max(10, min(240, mins))})
    return out[:limit]


def template_subtasks(title: str, est_min: int | None) -> list[dict]:
    est = max(30, est_min or 30)
    a = max(10, round(est * 0.2 / 5) * 5)
    return [{"title": f"Plan and gather what you need: {title}", "est_min": a}, {"title": f"Do the main work: {title}", "est_min": max(10, est - 2 * a)},
            {"title": f"Review and finish: {title}", "est_min": a}]


def break_down(title: str, est_min: int | None, model="llama3.2", host=None, temperature=0.3) -> list[dict]:
    prompt = (f"Break this task into 3-6 concrete, ordered subtasks that together take about {est_min or 60} minutes.\nTASK: {title}\n"
              'Return JSON: {"subtasks": [{"title": "...", "est_min": 20}]}')
    return normalize_subtasks(_chat(prompt, model, host, temperature))


def normalize_summary(d: dict) -> dict:
    lst = lambda v: [str(x).strip() for x in v if str(x).strip()] if isinstance(v, list) else []
    return {"summary": str(d.get("summary") or "").strip(), "wins": lst(d.get("wins")), "focus": lst(d.get("focus"))}


def review_summary(facts: str, model="llama3.2", host=None, temperature=0.4) -> dict:
    prompt = (f"Here is the user's weekly review data:\n{facts}\n\nWrite an encouraging, honest summary. Do not invent tasks. "
              'Return JSON: {"summary": "2-3 sentences", "wins": ["max 3"], "focus": ["max 3 priorities for next week"]}')
    return normalize_summary(_chat(prompt, model, host, temperature))
