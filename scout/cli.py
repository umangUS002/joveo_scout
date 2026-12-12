"""Command-line interface.

    python -m scout "Data Analyst, Bangalore"
    python -m scout "Engineer, Texas" --review-plan --out samples/02_ambiguous_engineer_texas
    python -m scout "Engineer, Texas" --answer "Software engineer" --answer "Austin"   # scripted answers
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import uuid

from langgraph.types import Command
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.prompt import Prompt
from rich.table import Table

from scout.config import preflight
from scout.graph import make_app
from scout.runner import describe_update, run_config, save_run


def _ask_clarification(console: Console, payload: dict, scripted: list[str]) -> dict:
    console.print(Panel.fit(
        "\n".join(f"• {a}" for a in payload.get("ambiguities") or []) or "The request needs a bit more detail.",
        title=f"[bold yellow]I need to check something (round {payload['round']})", border_style="yellow"))
    answers = {}
    for q in payload["questions"]:
        hint = f" [dim]({' / '.join(q['options'])})[/dim]" if q.get("options") else ""
        if scripted:
            answers[q["id"]] = scripted.pop(0)
            console.print(f"[bold]{q['question']}[/bold]{hint}\n  → {answers[q['id']]} [dim](scripted)[/dim]")
        else:
            answers[q["id"]] = Prompt.ask(f"[bold]{q['question']}[/bold]{hint}")
    return answers


def _review_plan(console: Console, payload: dict, auto: bool) -> object:
    p = payload["plan"]
    t = Table(title=f"Search plan (review {payload['review']})", show_header=False)
    for k in ("title_variants", "location", "country_code", "max_days_old", "target_postings",
              "title_must_match", "exclude_keywords", "rationale"):
        t.add_row(k, json.dumps(p[k]) if not isinstance(p[k], str) else p[k])
    console.print(t)
    if auto:
        console.print("[dim]Plan auto-approved.[/dim]")
        return "approve"
    console.print("Press Enter to approve, type feedback to re-plan, or 'edit field=value' (e.g. edit max_days_old=14).")
    reply = Prompt.ask("Plan", default="approve")
    if reply.lower().startswith("edit "):
        edits = {}
        for pair in reply[5:].split(","):
            if "=" in pair:
                k, v = (x.strip() for x in pair.split("=", 1))
                try:
                    edits[k] = json.loads(v)
                except json.JSONDecodeError:
                    edits[k] = v
        return {"action": "edit", "plan": edits}
    return reply


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="scout", description="Talent Market Scout agent")
    ap.add_argument("request", help='Hiring request, e.g. "Data Analyst, Bangalore"')
    ap.add_argument("--review-plan", action="store_true", help="Pause to approve/edit the search plan")
    ap.add_argument("--auto-approve", action="store_true", help="With --review-plan, show the plan but auto-approve")
    ap.add_argument("--answer", action="append", default=[], help="Pre-supplied answer(s) to clarifying questions")
    ap.add_argument("--out", help="Directory to save brief.json, brief.md and transcript.md")
    ap.add_argument("--user", default="default", help="User id for long-term memory")
    ap.add_argument("--thread", default=None, help="Thread id (default: random)")
    ap.add_argument("--quiet", action="store_true", help="Do not print the brief at the end")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    console = Console()
    problems = preflight()
    if problems:
        console.print(Panel("\n".join(f"• {p}" for p in problems) + "\n\nCopy .env.example to .env and fill it in.",
                            title="[red]Configuration needed", border_style="red"))
        return 2
    app = make_app()
    thread_id = args.thread or f"run-{uuid.uuid4().hex[:8]}"
    cfg = run_config(thread_id, args.user, args.review_plan)
    scripted = list(args.answer)
    transcript: list[str] = []

    console.print(Panel.fit(f"[bold]{args.request}[/bold]\nthread {thread_id}", title="Talent Market Scout"))
    payload: object = {"raw_request": args.request}
    while True:
        pause = None
        with console.status("[cyan]Working...", spinner="dots"):
            for chunk in app.stream(payload, cfg, stream_mode="updates"):
                for node, update in chunk.items():
                    if node == "__interrupt__":
                        pause = update[0].value
                        continue
                    line = describe_update(node, update)
                    transcript.append(f"`{node}`: {line}")
                    console.print(f"[green]✓[/green] [bold]{node}[/bold] [dim]{line}[/dim]")
                if pause:
                    break
        if not pause:
            break
        if pause["type"] == "clarification":
            answers = _ask_clarification(console, pause, scripted)
            transcript.append(f"**PAUSED (interrupt)** clarification round {pause['round']}: "
                              + "; ".join(f"{q['question']} -> {answers[q['id']]}" for q in pause["questions"]))
            payload = Command(resume=answers)
        else:
            decision = _review_plan(console, pause, args.auto_approve)
            transcript.append(f"**PAUSED (interrupt)** plan review: {decision}")
            payload = Command(resume=decision)

    state = app.get_state(cfg).values
    brief, md = state.get("brief"), state.get("brief_markdown", "")
    if not brief:
        console.print("[red]The run ended without a brief.[/red]")
        return 1
    if not args.quiet:
        console.print(Markdown(md))
    if args.out:
        paths = save_run(args.out, brief, md, transcript, args.request)
        console.print("[bold green]Saved:[/bold green] " + ", ".join(str(p) for p in paths))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
