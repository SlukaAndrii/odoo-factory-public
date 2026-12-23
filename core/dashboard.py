"""Dashboard: one static HTML page built from runs/, the proof packs. No LLM, no network.

    python3 -m core.dashboard [runs]      # writes runs/dashboard.html

Everything on the page is read from files the dispatcher wrote; every row links to the raw
file it came from, so a number can be checked against the primary record.
"""
from __future__ import annotations

import html
import json
import sys
from pathlib import Path

from .cost import summary as cost_summary

REVIEW = "review-"
STAGE_ORDER = ["candidate", "implement", "triage", "guard", "test", "holdout"]


def _json(p: Path):
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


def _events(task_dir: Path) -> list[dict]:
    f = task_dir / "events.jsonl"
    if not f.exists():
        return []
    out = []
    for line in f.read_text().splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def _stage(rdir: Path, name: str) -> dict:
    d = rdir / name
    st = {"name": name, "cost": None, "wall_s": None, "turns": None, "status": "", "detail": "",
          "link": f"{rdir.name}/{name}/"}
    c = _json(d / "cost.json")
    if c:
        st.update(cost=c.get("cost_usd") if c.get("cost_known", True) else None,
                  wall_s=c.get("wall_s"), turns=c.get("num_turns"))
        if c.get("is_error") or c.get("exit_code"):
            st.update(status="fail", detail=f"session error (exit {c.get('exit_code')})")
    if name == "guard" and (g := _json(d / "guard.json")):
        st.update(status="ok" if g.get("ok") else "fail",
                  detail=f"{g.get('changed_lines')} lines" + ("" if g.get("ok") else ": " + "; ".join(g.get("reasons", [])))
                  + ("; waived by exception: " + "; ".join(g["waived"]) if g.get("waived") else ""))
    elif name == "test" and (t := _json(d / "report.json")):
        ok = t.get("has_summary") and t.get("run", 0) > 0 and not t.get("failed") and not t.get("errors")
        st.update(status="ok" if ok else "fail",
                  detail=f"{t.get('failed')} failed, {t.get('errors')} errors of {t.get('run')}"
                         + ("" if t.get("has_summary") else " (no trusted summary)"))
    elif name == "holdout" and (h := _json(d / "holdouts.json")) is not None:
        if "holdout-run" in h or not h:
            st.update(status="fail", detail="run not trusted")
        else:
            n = sum(1 for v in h.values() if v)
            st.update(status="ok" if n == len(h) else "fail", detail=f"{n}/{len(h)} passed")
    elif name.startswith(REVIEW) and (v := _json(d / "verdict.json")):
        sev = [f.get("severity") for f in v.get("findings", [])]
        block = sum(1 for s in sev if s in ("critical", "important"))
        crit = v.get("criteria") or {}
        gaps = [a for a, s in crit.items() if s != "met"]
        st.update(status="fail" if block or gaps else "ok",
                  detail=f"{block} blocking, {len(sev) - block} minor" + (f"; not met: {', '.join(gaps)}" if gaps else ""))
    elif name.startswith(REVIEW) and st["status"] == "":
        st.update(status="fail", detail="no verdict")
    elif name == "candidate":
        st.update(status="ok", detail="fixed candidate, no agent session")
    elif name in ("implement", "triage") and st["status"] == "" and c:
        st.update(status="ok", detail=f"{c.get('num_turns')} turns")
    return st


def _rounds(task_dir: Path) -> list[dict]:
    out = []
    rdirs = sorted((p for p in task_dir.glob("r*") if p.is_dir() and p.name[1:].isdigit()),
                   key=lambda p: int(p.name[1:]))
    for rdir in rdirs:
        names = [n for n in STAGE_ORDER if (rdir / n).is_dir()]
        # review passes in the order they ran (their stage directory is created when they start)
        names += [p.name for p in sorted((p for p in rdir.iterdir() if p.is_dir() and p.name.startswith(REVIEW)),
                                         key=lambda p: (p.stat().st_mtime, p.name))]
        stages = [_stage(rdir, n) for n in names]
        out.append({"n": int(rdir.name[1:]), "stages": stages,
                    "cost": sum(s["cost"] or 0 for s in stages),
                    "diff": (rdir / "diff.patch").exists()})
    return out


def _attempts(events: list[dict]) -> list[dict]:
    """A run of the task ends with `ready` or `handback`; the commits before it are its rounds."""
    out, cur = [], {"rounds": [], "shas": None}

    def close_unfinished():
        cur.update(end=None, result="unfinished", reason="no end event (stopped or still running)")
        out.append(cur)

    for e in events:
        # A new run starts at its claim; before that event existed, a fixed candidate's commit
        # (one round per run, never a fix round) marks it too.
        new_run = e.get("event") == "claim" or (e.get("event") == "commits" and e.get("source") == "candidate")
        if new_run and cur["rounds"]:
            close_unfinished()
            cur = {"rounds": [], "shas": None}
        if e.get("event") == "commits":
            cur["rounds"].append(e.get("round"))
            cur["shas"] = e.get("shas")
            cur["source"] = e.get("source", "agent")
        elif e.get("event") in ("ready", "handback"):
            cur.update(end=e.get("at"), result=e["event"], reason=e.get("reason", ""), pr=e.get("pr"))
            out.append(cur)
            cur = {"rounds": [], "shas": None}
    if cur["rounds"]:
        close_unfinished()
    return out


def verdict_of(state: dict | None, rejected: dict | None, outcome: dict | None) -> str:
    if outcome and outcome.get("accepted"):
        return "ACCEPTED"
    if outcome and outcome.get("accepted") is False:
        return "DECLINED"
    s = (state or {}).get("state")
    if s == "review":
        return "READY"
    if rejected and (state or {}).get("reason", "").startswith("REJECTED"):
        return "REJECTED"
    if s == "handed_back":
        return "HANDED BACK"
    return (s or "unknown").upper()


def collect(runs_root: Path) -> dict:
    costs = cost_summary(runs_root)
    tasks = []
    for d in sorted(p for p in runs_root.iterdir() if p.is_dir() and not p.name.startswith("_")):
        state, rej, outcome = _json(d / "state.json"), _json(d / "rejected.json"), _json(d / "outcome.json")
        ev = _json(d / "evidence.json") or {}
        rounds = _rounds(d)
        review_cost = sum(s["cost"] or 0 for r in rounds for s in r["stages"] if s["name"].startswith(REVIEW))
        tasks.append({
            "id": d.name, "verdict": verdict_of(state, rej, outcome), "state": state or {},
            "outcome": outcome, "claim": _json(d / "claim.json") or {},
            "cost": costs["tasks"].get(d.name, {}).get("cost_usd", 0.0), "review_cost": review_cost,
            "rounds": rounds, "attempts": _attempts(_events(d)),
            "criteria": ev.get("criteria_evidence") or {}, "decision": ev.get("decision") or {},
            "verdicts": (ev.get("facts") or {}).get("verdicts", []),
        })
    total = costs["total_cost_usd"]
    review_total = sum(t["review_cost"] for t in tasks)
    waiting = [t["id"] for t in tasks if t["verdict"] == "READY"]
    return {"tasks": tasks, "total_cost": total, "accepted": costs["accepted"], "waiting": waiting,
            "cost_per_accepted": costs["cost_per_accepted_change_usd"],
            "unknown_cost_stages": costs["stages_without_cost"],
            "review_share": review_total / total if total else None,
            "attempts": sum(len(t["attempts"]) for t in tasks)}


# -- HTML -------------------------------------------------------------------------------------

CSS = """
:root{--bg:#fafaf8;--fg:#1c1c1a;--mut:#6b6b66;--line:#e3e2dc;--card:#fff;--ok:#2f7d4f;--bad:#b3402a;
--warn:#a26a00;--chip:#f0efe9;--mono:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
@media(prefers-color-scheme:dark){:root{--bg:#161615;--fg:#ecebe6;--mut:#9c9b94;--line:#2e2d2a;
--card:#1f1e1c;--ok:#6cc28f;--bad:#ef8a72;--warn:#e0b04a;--chip:#2a2926}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);
font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:1180px;margin:0 auto;padding:32px 24px 64px}
h1{font-size:24px;margin:0 0 4px}h2{font-size:18px;margin:36px 0 12px}h3{font-size:15px;margin:18px 0 8px}
.sub{color:var(--mut);margin:0 0 24px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px}
.kpi b{display:block;font-size:22px;font-variant-numeric:tabular-nums}.kpi span{color:var(--mut);font-size:13px}
table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--line);border-radius:10px;overflow:hidden}
th,td{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:12px;color:var(--mut);font-weight:600;text-transform:uppercase;letter-spacing:.03em}
tr:last-child td{border-bottom:0}td.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.tag{display:inline-block;padding:1px 8px;border-radius:99px;font-size:12px;font-weight:600;background:var(--chip)}
.READY,.ACCEPTED,.ok{color:var(--ok)}.REJECTED,.DECLINED,.fail{color:var(--bad)}.HANDED.BACK,.unfinished{color:var(--warn)}
.mono{font-family:var(--mono);font-size:13px}.mut{color:var(--mut)}a{color:inherit}
details{background:var(--card);border:1px solid var(--line);border-radius:10px;margin:10px 0;padding:0 16px}
summary{cursor:pointer;padding:12px 0;font-weight:600}details[open] summary{border-bottom:1px solid var(--line)}
.scroll{overflow-x:auto;border-radius:10px}details table{border:0;margin:6px 0 14px}.why{max-width:520px}
"""


def _e(x) -> str:
    return html.escape("" if x is None else str(x))


def _usd(x) -> str:
    return "н/д" if x is None else f"${x:.2f}"


def _short(shas) -> str:
    return ", ".join(f"{n}@{s[:7]}" for n, s in sorted((shas or {}).items()))


def render(data: dict) -> str:
    t = data["tasks"]
    count = lambda v: sum(1 for x in t if x["verdict"] == v)
    kpis = [("задач", len(t)), ("спроб (прогонів)", data["attempts"]), ("ready", count("READY")),
            ("REJECTED", count("REJECTED")), ("hand-back", count("HANDED BACK")),
            ("прийнято людиною", data["accepted"]),
            ("чекають рішення людини", len(data.get("waiting", []))),
            ("витрати, усього", _usd(data["total_cost"])),
            ("ціна прийнятої зміни", _usd(data["cost_per_accepted"])),
            ("частка рев'ю у витратах", "н/д" if data["review_share"] is None else f"{data['review_share']:.0%}")]
    out = ["<!doctype html><html lang='uk'><meta charset='utf-8'>",
           "<meta name='viewport' content='width=device-width,initial-scale=1'>",
           "<title>odoo-factory · dashboard</title><style>", CSS, "</style><main>",
           "<h1>odoo-factory · dashboard</h1>",
           f"<p class='sub'>Зібрано з <span class='mono'>runs/</span>. Кожне число має посилання на файл, з якого воно взяте."
           f"{' Стадій без відомої вартості: ' + str(data['unknown_cost_stages']) + '.' if data['unknown_cost_stages'] else ''}</p>",
           "<div class='kpis'>"]
    out += [f"<div class='kpi'><b>{_e(v)}</b><span>{_e(k)}</span></div>" for k, v in kpis]
    out.append("</div><h2>Задачі</h2><table><tr><th>Задача</th><th>Вердикт</th><th>Спроб</th><th>Раундів</th>"
               "<th>SHA</th><th class='n'>Витрати</th><th class='n'>з них рев'ю</th><th>Причина / результат</th></tr>")
    for x in t:
        last = x["attempts"][-1] if x["attempts"] else {}
        why = x["state"].get("reason") or x["state"].get("pr") or ""
        out.append(f"<tr><td><a href='#{_e(x['id'])}'>{_e(x['id'])}</a></td>"
                   f"<td><span class='tag {_e(x['verdict'])}'>{_e(x['verdict'])}</span></td>"
                   f"<td class='n'>{len(x['attempts'])}</td><td class='n'>{len(x['rounds'])}</td>"
                   f"<td class='mono'>{_e(_short(last.get('shas')))}</td>"
                   f"<td class='n'>{_usd(x['cost'])}</td><td class='n'>{_usd(x['review_cost'])}</td>"
                   f"<td class='why'>{_e(why[:260])}{'…' if len(why) > 260 else ''}</td></tr>")
    out.append("</table><h2>Деталі</h2>")
    for x in t:
        out.append(f"<details id='{_e(x['id'])}'><summary>{_e(x['id'])} · "
                   f"<span class='{_e(x['verdict'])}'>{_e(x['verdict'])}</span> · {_usd(x['cost'])}</summary>")
        exc = x["claim"].get("exceptions") or []
        if exc:
            out.append("<h3>Винятки політики</h3><table><tr><th>Правило</th><th>Шляхи</th><th>Хто</th>"
                       "<th>До</th><th>Причина</th></tr>")
            for e in exc:
                out.append(f"<tr><td class='mono'>{_e(e.get('rule'))}</td><td class='mono'>{_e(', '.join(e.get('paths', [])))}</td>"
                           f"<td>{_e(e.get('approved_by'))}</td><td class='mono'>{_e(e.get('expires'))}</td>"
                           f"<td class='why'>{_e(e.get('reason'))}</td></tr>")
            out.append("</table>")
        spec = x["claim"].get("spec_sha256")
        out.append(f"<p class='mut'>spec <span class='mono'>{_e((spec or 'без хешу')[:12])}</span> · "
                   f"<a href='{_e(x['id'])}/events.jsonl'>events.jsonl</a> · "
                   f"<a href='{_e(x['id'])}/state.json'>state.json</a> · "
                   f"<a href='{_e(x['id'])}/evidence.json'>evidence.json</a></p>")
        if x["attempts"]:
            out.append("<h3>Спроби</h3><table><tr><th>#</th><th>Раунди</th><th>Джерело</th><th>SHA</th>"
                       "<th>Кінець</th><th>Результат</th></tr>")
            for i, a in enumerate(x["attempts"], 1):
                out.append(f"<tr><td class='n'>{i}</td><td class='mono'>{_e(', '.join(f'r{r}' for r in a['rounds']))}</td>"
                           f"<td>{_e(a.get('source'))}</td><td class='mono'>{_e(_short(a.get('shas')))}</td>"
                           f"<td class='mono'>{_e((a.get('end') or '')[:19].replace('T', ' '))}</td>"
                           f"<td class='why'><span class='{_e(a['result'])}'>{_e(a['result'])}</span> "
                           f"{_e(a.get('reason', '')[:300])}</td></tr>")
            out.append("</table>")
        if x["criteria"]:
            out.append("<h3>Критерії → докази (останній прогін)</h3><table><tr><th>AC</th><th>Доказ</th><th>Результат</th></tr>")
            for ac, r in x["criteria"].items():
                if "holdouts" in r:
                    res = "<span class='ok'>пройшли</span>" if r.get("passed") else "<span class='fail'>впали</span>"
                    proof = ", ".join(h.split(":")[-1].split(".")[-1] for h in r["holdouts"])
                else:
                    res, proof = ("<span class='mut'>review-only</span>", r.get("review_only", "")) if "review_only" in r \
                        else ("<span class='fail'>не покрито</span>", "")
                out.append(f"<tr><td class='mono'>{_e(ac)}</td><td class='mono'>{_e(proof)}</td><td>{res}</td></tr>")
            out.append("</table>")
        for r in x["rounds"]:
            out.append(f"<h3>Раунд r{r['n']} · {_usd(r['cost'])}"
                       + (f" · <a href='{_e(x['id'])}/r{r['n']}/diff.patch'>diff</a>" if r["diff"] else "") + "</h3>")
            out.append("<table><tr><th>Стадія</th><th>Стан</th><th class='n'>Час, с</th><th class='n'>Кроків</th>"
                       "<th class='n'>Вартість</th><th>Деталі</th></tr>")
            for s in r["stages"]:
                out.append(f"<tr><td><a href='{_e(x['id'])}/{_e(s['link'])}'>{_e(s['name'])}</a></td>"
                           f"<td class='{_e(s['status'])}'>{_e(s['status'] or '—')}</td>"
                           f"<td class='n'>{'' if s['wall_s'] is None else f'{s['wall_s']:.0f}'}</td>"
                           f"<td class='n'>{_e(s['turns'] or '')}</td>"
                           f"<td class='n'>{'' if s['cost'] is None and s['wall_s'] is None else _usd(s['cost'])}</td>"
                           f"<td class='why'>{_e(s['detail'][:300])}</td></tr>")
            out.append("</table>")
        findings = [(v.get("reviewer"), f) for v in x["verdicts"] for f in v.get("findings", [])]
        if findings:
            out.append("<h3>Зауваження рев'ю (останній прогін)</h3><table><tr><th>Прохід</th><th>Серйозність</th><th>Що</th></tr>")
            for rv, f in sorted(findings, key=lambda p: ["critical", "important", "minor"].index(p[1].get("severity"))
                                if p[1].get("severity") in ("critical", "important", "minor") else 3):
                out.append(f"<tr><td>{_e(rv)}</td><td class='{'fail' if f.get('severity') in ('critical', 'important') else 'mut'}'>"
                           f"{_e(f.get('severity'))}</td><td class='why'>{_e((f.get('summary') or '')[:400])}</td></tr>")
            out.append("</table>")
        out.append("</details>")
    out.append("</main></html>")
    page = "\n".join(out)
    # Wide tables scroll inside their own box on a narrow screen.
    return page.replace("<table>", "<div class='scroll'><table>").replace("</table>", "</table></div>")


def build(runs_root: Path) -> Path:
    page = runs_root / "dashboard.html"
    page.write_text(render(collect(runs_root)))
    return page


if __name__ == "__main__":
    print(build(Path(sys.argv[1] if len(sys.argv) > 1 else "runs")))
