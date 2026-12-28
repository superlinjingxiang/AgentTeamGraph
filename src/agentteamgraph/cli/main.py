"""AgentTeamGraph CLI (`atg`): mission, agent, mcp, init, demo, scan, plan, approve, revenue, packs, and serve."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import typer
import uvicorn
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table

from agentteamgraph.agents.preset_loader import list_presets
from agentteamgraph.core.config import RuntimeSettings, save_portfolio_config
from agentteamgraph.core.policy import PolicyViolation
from agentteamgraph.core.schemas import (
    AdaptersConfig,
    AgentSpec,
    AgentStatus,
    ApprovalAction,
    ApprovalDecision,
    ExecutionMode,
    GitHubConfig,
    MissionSpec,
    PortfolioConfig,
    RepoRef,
    RevenueEntry,
    RevenueGoal,
    RiskLevel,
    SubAgentProfile,
    TrackConfig,
)
from agentteamgraph.graph.runtime import AgentTeamRuntime
from agentteamgraph.packs.registry import PackRegistry
from agentteamgraph.scanners.github_scanner import PortfolioScanner

app = typer.Typer(
    name="atg",
    help="AgentTeamGraph: Prompt-Driven Hierarchical Multi-Agent Executive Control Plane.",
    no_args_is_help=True,
)
revenue_app = typer.Typer(help="Log and inspect side-hustle revenue entries.")
mission_app = typer.Typer(
    help="Initialize, run, and inspect v0.2 prompt-driven multi-agent missions.",
    no_args_is_help=True,
)
agent_app = typer.Typer(
    help="Spawn, list, update, assign, and terminate managed sub-agents.",
    no_args_is_help=True,
)
app.add_typer(revenue_app, name="revenue")
app.add_typer(mission_app, name="mission")
app.add_typer(agent_app, name="agent")

console = Console()


def _classify_repo_to_track(name: str, description: str) -> str:
    """Heuristic classifier used only during local `atg init --from-github` bootstrap."""
    hay = f"{name} {description}".lower()
    quant_kw = ("quant", "stock", "fund", "trading", "backtest", "alpha", "量化", "股票", "基金")
    content_kw = (
        "film",
        "video",
        "media",
        "douyin",
        "xiaohongshu",
        "tiktok",
        "youtube",
        "upload",
        "keyword",
        "outdoor",
        "animation",
        "tesla",
        "抖音",
        "小红书",
        "漫剧",
        "户外",
        "短剧",
        "自媒体",
    )
    if any(k in hay for k in quant_kw):
        return "quant"
    if any(k in hay for k in content_kw):
        return "content"
    return "discovery"


@app.command()
def packs() -> None:
    """List installed pluggable LangGraph Track Packs."""
    registry = PackRegistry()
    table = Table(title="Installed AgentTeamGraph Track Packs")
    table.add_column("Pack ID", style="cyan", no_wrap=True)
    table.add_column("Name", style="bold")
    table.add_column("Description")
    for p in registry.list_packs():
        table.add_row(p["pack_id"], p["display_name"], p["description"])
    console.print(table)


@app.command()
def init(
    from_github: str = typer.Option(
        "", "--from-github", help="GitHub username to scan and auto-map repositories."
    ),
    target_revenue: float = typer.Option(
        30000.0, "--target", help="Monthly revenue North Star target."
    ),
    current_revenue: float = typer.Option(0.0, "--current", help="Current monthly revenue."),
    currency: str = typer.Option("CNY", "--currency", help="Currency code (e.g. CNY, USD)."),
    weekly_hours: float = typer.Option(20.0, "--hours", help="Available weekly side-hustle hours."),
    output: str = typer.Option(
        ".local/portfolio.yaml", "--output", help="Output path (gitignored .local/ recommended)."
    ),
    include_private: bool = typer.Option(
        True, "--include-private/--public-only", help="Include private GitHub repos."
    ),
    max_repos: int = typer.Option(
        12, "--max-repos", help="Maximum most-recently-pushed repos to include."
    ),
) -> None:
    """Initialize a private gitignored `.local/portfolio.yaml` from your GitHub account."""
    settings = RuntimeSettings()
    out_path = Path(output)

    content_repos: list[RepoRef] = []
    quant_repos: list[RepoRef] = []
    discovery_repos: list[RepoRef] = []

    if from_github:
        console.print(f"[cyan]Discovering recent GitHub repositories for `{from_github}`...[/cyan]")
        scanner = PortfolioScanner(settings=settings, demo=False)
        discovered = asyncio.run(
            scanner.discover_github_repos(
                owner=from_github, limit=max_repos, include_private=include_private
            )
        )
        if not discovered:
            console.print(
                "[yellow]No GitHub repositories returned. Ensure `gh auth status` is logged in or set `GITHUB_TOKEN`.[/yellow]"
            )
        for item in discovered:
            bucket = _classify_repo_to_track(item["name"], item["description"])
            ref = RepoRef(
                name=item["name"],
                owner=from_github,
                role=item["description"] or f"{item['language'] or 'Project'} repository",
                source="github",
            )
            if bucket == "content":
                content_repos.append(ref)
            elif bucket == "quant":
                quant_repos.append(ref)
            else:
                discovery_repos.append(ref)

    tracks = [
        TrackConfig(
            id="content_matrix",
            name="Content & Media Matrix",
            pack="content_media",
            priority=1,
            weekly_hours_cap=round(weekly_hours * 0.45, 1),
            target_monthly_revenue=round(target_revenue * 0.5, 0),
            current_monthly_revenue=current_revenue,
            monetization_model="Vertical short-video distribution, commercial templates, and affiliate/lead funnels",
            repos=content_repos[:6],
        ),
        TrackConfig(
            id="quant_lab",
            name="Systematic Quant Research",
            pack="quant_research",
            priority=2,
            weekly_hours_cap=round(weekly_hours * 0.35, 1),
            target_monthly_revenue=round(target_revenue * 0.35, 0),
            current_monthly_revenue=0.0,
            monetization_model="Spec-driven research, walk-forward backtests, and paper-validated strategies (no auto live orders)",
            repos=quant_repos[:4],
        ),
        TrackConfig(
            id="track3_discovery",
            name="Track 3: Opportunity Discovery",
            pack="opportunity_discovery",
            priority=3,
            weekly_hours_cap=round(weekly_hours * 0.2, 1),
            target_monthly_revenue=round(target_revenue * 0.15, 0),
            current_monthly_revenue=0.0,
            monetization_model="Dormant SEO micro-tools, indie micro-SaaS, and open-source leverage",
            repos=discovery_repos[:4],
        ),
    ]

    portfolio = PortfolioConfig(
        founder_name=from_github or "Solo Founder",
        timezone="Asia/Shanghai",
        weekly_hours_budget=weekly_hours,
        north_star=RevenueGoal(
            target_monthly_revenue=target_revenue,
            current_monthly_revenue=current_revenue,
            currency=currency,
            notes="Focus weekly hours on highest cashflow proximity bottlenecks.",
        ),
        github=GitHubConfig(
            owner=from_github,
            use_gh_cli=True,
            include_private=include_private,
        ),
        tracks=tracks,
        adapters=AdaptersConfig(),
    )

    saved = save_portfolio_config(portfolio, out_path)
    console.print(
        Panel.fit(
            f"[green]Initialized private portfolio profile:[/green] `{saved}`\n"
            f"- Content & Media repos mapped: {len(content_repos[:6])}\n"
            f"- Quant Research repos mapped: {len(quant_repos[:4])}\n"
            f"- Track 3 Discovery repos mapped: {len(discovery_repos[:4])}\n\n"
            "[dim]Tip: `.local/` is gitignored so your private repo names and goals stay strictly local.[/dim]",
            title="AgentTeamGraph Init Complete",
        )
    )


@app.command()
def scan(
    portfolio: str | None = typer.Option(None, "--portfolio", help="Path to portfolio YAML."),
    demo: bool = typer.Option(False, "--demo", help="Run offline demo scan with zero API keys."),
) -> None:
    """Scan all repositories in the portfolio and display engineering & monetization telemetry."""
    rt = AgentTeamRuntime(portfolio_path=portfolio, demo=demo)
    console.print(
        f"[cyan]Scanning portfolio from `{rt.resolved_portfolio_path}` (demo={demo})...[/cyan]"
    )
    telemetry = asyncio.run(rt.scan())

    table = Table(title=f"Portfolio Telemetry ({len(telemetry)} repositories)")
    table.add_column("Track", style="magenta")
    table.add_column("Repo", style="cyan bold")
    table.add_column("Lang")
    table.add_column("Recency")
    table.add_column("Backlog")
    table.add_column("Signals / Error")

    for r in telemetry:
        recency = f"{r.days_since_last_push}d ago" if r.days_since_last_push is not None else "n/a"
        backlog = (
            f"{r.backlog.completed}/{r.backlog.total} ({r.backlog.completion_pct}%)"
            if r.backlog.total > 0
            else "-"
        )
        sig = (
            f"[red]{r.scan_error}[/red]"
            if r.scan_error
            else ", ".join(r.detected_signals[:4]) or "ok"
        )
        table.add_row(r.track_id, r.repo_name, r.primary_language or "-", recency, backlog, sig)

    console.print(table)


@app.command()
def plan(
    portfolio: str | None = typer.Option(None, "--portfolio", help="Path to portfolio YAML."),
    focus: str | None = typer.Option(None, "--focus", help="Limit planning to a single track ID."),
    instruction: str = typer.Option(
        "", "--instruction", help="Optional strategic focus instruction."
    ),
    demo: bool = typer.Option(False, "--demo", help="Use offline demo mode."),
    dry_run: bool | None = typer.Option(
        None, "--dry-run/--execute", help="Simulate side effects vs execute approved adapters."
    ),
    auto_approve: bool = typer.Option(
        False,
        "--auto-approve",
        help="Automatically approve HITL gate (useful for non-interactive CI/demo).",
    ),
) -> None:
    """Run the AgentTeamGraph LangGraph CEO Team: Scan -> Diagnose -> Parallel Track Packs -> HITL Approval -> Dispatch."""
    rt = AgentTeamRuntime(portfolio_path=portfolio, demo=demo)
    console.print(
        Panel.fit(
            f"Portfolio: `{rt.resolved_portfolio_path}`\n"
            f"LLM Mode: `{'demo (offline)' if rt.router.is_demo else 'live'}` | "
            f"North Star: `{rt.portfolio.north_star.current_monthly_revenue:,.0f} -> "
            f"{rt.portfolio.north_star.target_monthly_revenue:,.0f} {rt.portfolio.north_star.currency}/mo`",
            title="AgentTeamGraph CEO Multi-Agent Run",
        )
    )

    run_out = asyncio.run(
        rt.start_plan_run(focus_track=focus, focus_instruction=instruction, dry_run=dry_run)
    )

    console.print("\n[bold]LangGraph Execution Trace:[/bold]")
    for step in run_out.get("node_trace", []):
        console.print(f"  [green]•[/green] {step}")

    if run_out["status"] == "interrupted":
        pending = run_out["pending_approval"]
        tid = run_out["thread_id"]
        console.print(
            Panel.fit(
                f"LangGraph paused at `hitl_approval_gate` (thread_id=`{tid}`).\n"
                f"Review {len(pending['work_orders'])} proposed work order(s) before dispatch:",
                title="Human-in-the-Loop Approval Required",
                border_style="yellow",
            )
        )

        for wo in pending["work_orders"]:
            preview_txt = pending["previews"].get(wo["id"], "")
            console.print(
                f"\n[bold cyan]#{wo['priority_rank']} [{wo['track_id']}] {wo['title']}[/bold cyan] (`{wo['id']}`)"
            )
            console.print(
                f"  Repo: `{wo['repo_name']}` | Adapter: `{wo['adapter_type']}` | Effort: `{wo['effort_hours']}h` | Risk: `{wo['risk_level']}`"
            )
            console.print(f"  Preview: [dim]{preview_txt}[/dim]")

        if auto_approve:
            choice = "approve_all"
            console.print(
                "\n[green]--auto-approve enabled: resuming LangGraph via Command(resume='approve_all')...[/green]"
            )
        else:
            raw_choice = (
                typer.prompt(
                    "\nDecision ([a]pprove all / [r]eject all / [l]eave pending for Web UI)",
                    default="a",
                )
                .strip()
                .lower()
            )
            if raw_choice.startswith("l"):
                console.print(
                    f"[yellow]Thread `{tid}` remains durably checkpointed. Approve later via `atg approve {tid}` or the Web UI.[/yellow]"
                )
                return
            choice = "approve_all" if raw_choice.startswith("a") else "reject_all"

        final_out = asyncio.run(rt.resume_plan_run(thread_id=tid, decisions=choice))
        _render_completed_output(final_out)
    else:
        _render_completed_output(run_out)


@app.command()
def approve(
    thread_id: str = typer.Argument(..., help="Paused LangGraph thread_id."),
    reject_all: bool = typer.Option(False, "--reject-all", help="Reject all pending work orders."),
    portfolio: str | None = typer.Option(None, "--portfolio", help="Path to portfolio YAML."),
    demo: bool = typer.Option(False, "--demo", help="Use demo SQLite checkpointer."),
) -> None:
    """Inspect and resume a paused LangGraph HITL thread."""
    rt = AgentTeamRuntime(portfolio_path=portfolio, demo=demo)
    pending = asyncio.run(rt.get_pending_approval(thread_id))
    if pending is None:
        console.print(f"[yellow]No pending HITL interrupt found for thread `{thread_id}`.[/yellow]")
        raise typer.Exit(code=1)

    decisions = [
        ApprovalDecision(
            work_order_id=wo.id,
            action=ApprovalAction.REJECT if reject_all else ApprovalAction.APPROVE,
            reviewer_note="CLI decision",
        )
        for wo in pending.work_orders
    ]
    out = asyncio.run(rt.resume_plan_run(thread_id=thread_id, decisions=decisions))
    _render_completed_output(out)


@app.command()
def demo(
    auto_approve: bool = typer.Option(
        True, "--auto-approve/--interactive", help="Auto-approve HITL step in demo run."
    ),
) -> None:
    """Run a zero-key, offline end-to-end AgentTeamGraph demonstration."""
    plan(
        portfolio=None,
        focus=None,
        instruction="Demonstrate full scan, revenue diagnosis, parallel track packs, HITL gate, and ExecPlan dispatch.",
        demo=True,
        dry_run=False,
        auto_approve=auto_approve,
    )


@revenue_app.command("log")
def revenue_log(
    track: str = typer.Option(..., "--track", help="Track ID (e.g. content_matrix)."),
    amount: float = typer.Option(..., "--amount", help="Amount in portfolio currency."),
    month: str = typer.Option(
        datetime.now(UTC).strftime("%Y-%m"),
        "--month",
        help="Period month YYYY-MM.",
    ),
    category: str = typer.Option("revenue", "--category", help="revenue | expense"),
    note: str = typer.Option("", "--note", help="Revenue source note."),
    portfolio: str | None = typer.Option(None, "--portfolio"),
    demo: bool = typer.Option(False, "--demo"),
) -> None:
    """Record a revenue or expense entry in the local ledger."""
    rt = AgentTeamRuntime(portfolio_path=portfolio, demo=demo)

    async def _save() -> RevenueEntry:
        await rt.initialize()
        entry = RevenueEntry(
            track_id=track,
            period_month=month,
            amount=amount,
            currency=rt.portfolio.north_star.currency,
            category=category,
            note=note,
        )
        return await rt.app_store.add_revenue_entry(entry)

    saved = asyncio.run(_save())
    console.print(
        f"[green]Logged {saved.category}:[/green] `{saved.amount:,.2f} {saved.currency}` for `{saved.track_id}` ({saved.period_month})."
    )


@revenue_app.command("list")
def revenue_list(
    portfolio: str | None = typer.Option(None, "--portfolio"),
    demo: bool = typer.Option(False, "--demo"),
) -> None:
    """Display recent revenue ledger entries."""
    rt = AgentTeamRuntime(portfolio_path=portfolio, demo=demo)

    async def _load() -> list[RevenueEntry]:
        await rt.initialize()
        return await rt.app_store.list_revenue_entries()

    entries = asyncio.run(_load())
    table = Table(title="Revenue Ledger")
    table.add_column("Month")
    table.add_column("Track", style="cyan")
    table.add_column("Type")
    table.add_column("Amount", justify="right")
    table.add_column("Note")
    for e in entries:
        table.add_row(
            e.period_month, e.track_id, e.category, f"{e.amount:,.2f} {e.currency}", e.note
        )
    console.print(table)


@app.command()
def mcp(
    root: str | None = typer.Option(
        None,
        "--root",
        help="AgentTeamGraph repository root directory (ensures .local/ resolves cleanly from any CWD).",
    ),
    portfolio: str | None = typer.Option(None, "--portfolio", help="Path to portfolio YAML."),
    demo: bool = typer.Option(False, "--demo", help="Expose offline demo portfolio over MCP."),
) -> None:
    """Run the AgentTeamGraph stdio MCP server for zero-API-key Antigravity / Claude Code / Codex integration."""
    from agentteamgraph.mcp_server.server import run_stdio_server

    run_stdio_server(
        root_dir=Path(root) if root else None,
        portfolio_path=portfolio,
        demo=demo,
    )


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", "--host", help="Bind host."),
    port: int = typer.Option(8000, "--port", help="Bind port."),
    portfolio: str | None = typer.Option(None, "--portfolio", help="Path to portfolio YAML."),
    demo: bool = typer.Option(False, "--demo", help="Launch server in offline demo mode."),
) -> None:
    """Launch the FastAPI backend + AgentTeamGraph Web Command Center."""
    from agentteamgraph.server.app import create_app

    fastapi_app = create_app(portfolio_path=portfolio, demo=demo)
    console.print(
        Panel.fit(
            f"AgentTeamGraph Command Center starting at [bold cyan]http://{host}:{port}[/bold cyan]\n"
            f"API Docs: `http://{host}:{port}/docs` | Mode: `{'demo' if demo else 'local/live'}`",
            title="AgentTeamGraph Server",
        )
    )
    uvicorn.run(fastapi_app, host=host, port=port, log_level="info")


def _render_completed_output(result: dict[str, Any]) -> None:
    plan_data = result.get("plan")
    if plan_data and plan_data.get("markdown_brief"):
        console.print()
        console.print(Markdown(plan_data["markdown_brief"]))

    dispatches = result.get("dispatch_results", [])
    if dispatches:
        table = Table(title="Worker Dispatch Results")
        table.add_column("Work Order", style="cyan")
        table.add_column("Adapter")
        table.add_column("Status")
        table.add_column("Summary")
        for d in dispatches:
            table.add_row(d["work_order_id"], d["adapter_type"], d["status"], d["summary"])
        console.print(table)


# ------------------------------------------------------------------
# v0.2 Generic Control-Plane CLI Commands (`atg mission` & `atg agent`)
# ------------------------------------------------------------------


@mission_app.command("init")
def mission_init(
    prompt: str = typer.Option(..., "--prompt", help="Natural-language mission prompt."),
    workspace: list[str] | None = typer.Option(
        None, "--workspace", help="Local workspace directory to mount (repeatable)."
    ),
    role: str = typer.Option("", "--role", help="Optional top-level executive role."),
    preset: str = typer.Option(
        "",
        "--preset",
        help=(
            "Optional preset ID (e.g. software_delivery, research_team, "
            "solo_founder, deep_engineering_team)."
        ),
    ),
    max_rounds: int = typer.Option(
        3, "--max-rounds", min=1, max=20, help="Maximum autonomous feedback rounds."
    ),
    demo: bool = typer.Option(False, "--demo", help="Initialize in offline demo mode."),
) -> None:
    """Compile a prompt + workspace paths into a MissionSpec and root executive agent."""
    rt = AgentTeamRuntime(demo=demo)
    try:
        result = asyncio.run(
            rt.init_mission(
                prompt=prompt,
                workspace_paths=workspace or [],
                executive_role=role,
                preset=preset.strip() or None,
                max_rounds=max_rounds,
            )
        )
    except (PolicyViolation, ValueError, FileNotFoundError) as exc:
        console.print(f"[red]Failed to initialize mission:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    mission_data = result.get("mission", {})
    root_data = result.get("root_agent", {})
    agents_data = result.get("agents", [])
    ws_lines = [
        f"  - {ws['id']}: {ws['name']} ({ws['root_path']})"
        for ws in mission_data.get("workspaces", [])
    ]
    ws_block = "\n".join(ws_lines) if ws_lines else "  (none)"

    console.print(
        Panel.fit(
            f"[green]Mission initialized[/green]\n"
            f"Mission ID: {mission_data.get('mission_id', '')}\n"
            f"Thread ID: {result.get('thread_id', '')}\n"
            f"Title: {mission_data.get('title', '')}\n"
            f"Executive Role: {mission_data.get('executive_role', '')}\n"
            f"Preset: {mission_data.get('preset') or '(none)'}\n"
            f"Root Agent ID: {root_data.get('agent_id', '')}\n"
            f"Total Agents: {len(agents_data)}\n"
            f"Workspaces:\n{ws_block}",
            title="AgentTeamGraph v0.2 Mission",
        )
    )


@mission_app.command("list")
def mission_list(
    status: str | None = typer.Option(None, "--status", help="Filter by mission status."),
    demo: bool = typer.Option(False, "--demo", help="Read from demo SQLite store."),
) -> None:
    """List initialized v0.2 missions."""
    rt = AgentTeamRuntime(demo=demo)

    async def _load() -> list[MissionSpec]:
        await rt.initialize()
        return await rt.app_store.list_missions(status=status)

    missions = asyncio.run(_load())
    table = Table(title=f"AgentTeamGraph Missions ({len(missions)})")
    table.add_column("Mission ID", style="cyan", no_wrap=True)
    table.add_column("Title", style="bold")
    table.add_column("Preset")
    table.add_column("Role")
    table.add_column("Workspaces", justify="right")
    table.add_column("Max Rounds", justify="right")
    for m in missions:
        table.add_row(
            m.mission_id,
            m.title,
            m.preset or "-",
            m.executive_role,
            str(len(m.workspaces)),
            str(m.budget.max_rounds),
        )
    console.print(table)


@mission_app.command("run")
def mission_run(
    mission_id: str = typer.Argument(..., help="Mission ID to execute."),
    instruction: str = typer.Option(
        "", "--instruction", help="Optional run-specific executive instruction."
    ),
    dry_run: bool = typer.Option(
        True, "--dry-run/--execute", help="Simulate side effects vs execute approved adapters."
    ),
    demo: bool = typer.Option(False, "--demo", help="Run in offline demo mode."),
) -> None:
    """Run the v0.2 LangGraph autonomous feedback loop for a mission."""
    rt = AgentTeamRuntime(demo=demo)
    try:
        result = asyncio.run(
            rt.start_mission_run(
                mission_id=mission_id,
                instruction=instruction,
                dry_run=dry_run,
            )
        )
    except (PolicyViolation, KeyError, LookupError, ValueError) as exc:
        console.print(f"[red]Failed to run mission `{mission_id}`:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    status = str(result.get("status", "unknown"))
    tid = str(result.get("thread_id", ""))
    console.print(
        Panel.fit(
            f"Mission ID: {mission_id}\nThread ID: {tid}\nStatus: {status}",
            title="AgentTeamGraph Mission Run",
        )
    )
    for step in result.get("node_trace", []):
        console.print(f"  [green]•[/green] {step}")

    if status == "interrupted":
        console.print(
            f"[yellow]Mission paused at HITL approval gate (thread_id={tid}). "
            "Resume via MCP `atg_resume_approval` or API.[/yellow]"
        )
        return

    _render_completed_output(result)


@mission_app.command("report")
def mission_report(
    mission_id: str = typer.Argument(..., help="Mission ID to inspect."),
    include_feedbacks: bool = typer.Option(
        True, "--feedbacks/--no-feedbacks", help="Include sub-agent feedback summaries."
    ),
    demo: bool = typer.Option(False, "--demo", help="Read from demo SQLite store."),
) -> None:
    """Display the executive report, agent tree, and round verdicts for a mission."""
    rt = AgentTeamRuntime(demo=demo)
    try:
        report = asyncio.run(
            rt.get_mission_report(mission_id, include_agent_feedbacks=include_feedbacks)
        )
    except (KeyError, LookupError, ValueError) as exc:
        console.print(f"[red]Failed to load mission report:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    mission_data = report.get("mission", {})
    agent_count = int(report.get("agent_count", len(report.get("agent_tree", []))))
    rounds_data = report.get("rounds", [])
    console.print(
        Panel.fit(
            f"Mission ID: {mission_data.get('mission_id', mission_id)}\n"
            f"Title: {mission_data.get('title', '')}\n"
            f"Objective: {mission_data.get('objective', '')}\n"
            f"Agents: {agent_count} | Rounds: {len(rounds_data)}",
            title="Mission Executive Report",
        )
    )

    if rounds_data:
        r_table = Table(title="Evaluation Rounds")
        r_table.add_column("Round", justify="right")
        r_table.add_column("Decision", style="cyan")
        r_table.add_column("Summary")
        for r in rounds_data:
            r_table.add_row(
                str(r.get("round_index", "")),
                str(r.get("decision", "")),
                str(r.get("summary", "")),
            )
        console.print(r_table)

    brief = str(report.get("markdown_report") or report.get("markdown_brief") or "")
    if not brief and isinstance(report.get("plan"), dict):
        brief = str(report["plan"].get("markdown_brief") or "")
    if brief:
        console.print()
        console.print(Markdown(brief))


@mission_app.command("presets")
def mission_presets() -> None:
    """List available built-in v0.2 domain presets."""
    presets = list_presets()
    table = Table(title=f"Available AgentTeamGraph Presets ({len(presets)})")
    table.add_column("Preset ID", style="cyan", no_wrap=True)
    table.add_column("Name", style="bold")
    table.add_column("Executive Role")
    table.add_column("Default Agents", justify="right")
    table.add_column("Description")
    for p in presets:
        default_agents = p.get("default_agents", [])
        agent_count = (
            len(default_agents)
            if isinstance(default_agents, list)
            else int(p.get("default_agent_count", 0))
        )
        table.add_row(
            str(p.get("preset_id", "")),
            str(p.get("display_name", "")),
            str(p.get("executive_role", "")),
            str(agent_count),
            str(p.get("description", "")),
        )
    console.print(table)


@agent_app.command("spawn")
def agent_spawn(
    mission: str = typer.Option(..., "--mission", help="Target mission ID."),
    parent: str = typer.Option(..., "--parent", help="Parent agent ID."),
    name: str = typer.Option(..., "--name", help="Sub-agent display name."),
    role: str = typer.Option(..., "--role", help="Sub-agent specialist role."),
    prompt: str = typer.Option(..., "--prompt", help="Sub-agent system prompt."),
    workspace_id: list[str] | None = typer.Option(
        None, "--workspace-id", help="Scoped workspace ID (repeatable)."
    ),
    path: list[str] | None = typer.Option(
        None, "--path", help="Allowed path inside mounted workspace (repeatable)."
    ),
    risk: str = typer.Option(
        "read_only", "--risk", help="Risk ceiling: read_only | write_low | write_high."
    ),
    execution_mode: str = typer.Option(
        "langgraph_prompt",
        "--execution-mode",
        help="Execution mode: langgraph_prompt | pack_subgraph | worker_adapter | deep_agent.",
    ),
    members_json: str = typer.Option(
        "[]",
        "--members-json",
        help="Optional JSON list of L2 SubAgentProfile dicts for deep_agent team leads.",
    ),
    code_interpreter: bool = typer.Option(
        True,
        "--code-interpreter/--no-code-interpreter",
        help="Enable QuickJS CodeInterpreterMiddleware for deep_agent team leads.",
    ),
    demo: bool = typer.Option(False, "--demo", help="Use demo SQLite store."),
) -> None:
    """Spawn a new scoped sub-agent under a parent agent."""
    try:
        risk_enum = RiskLevel(risk.strip())
    except ValueError as exc:
        console.print(f"[red]Invalid risk level `{risk}`:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    try:
        mode_enum = ExecutionMode(execution_mode.strip())
    except ValueError as exc:
        console.print(f"[red]Invalid execution mode `{execution_mode}`:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    try:
        raw_members = json.loads(members_json.strip() or "[]")
        if not isinstance(raw_members, list):
            raise ValueError(
                f"Expected --members-json to be a JSON list, got {type(raw_members).__name__}."
            )
        profiles = [SubAgentProfile.model_validate(item) for item in raw_members]
    except (json.JSONDecodeError, ValueError) as exc:
        console.print(f"[red]Invalid --members-json:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    rt = AgentTeamRuntime(demo=demo)

    async def _spawn() -> tuple[AgentSpec, bool]:
        await rt.initialize()
        return await rt.agent_manager.spawn_agent(
            mission_id=mission,
            parent_id=parent,
            name=name,
            role=role,
            system_prompt=prompt,
            workspace_ids=workspace_id or None,
            allowed_paths=path or None,
            risk_ceiling=risk_enum,
            execution_mode=mode_enum,
            subagent_profiles=profiles or None,
            use_code_interpreter=code_interpreter,
        )

    try:
        spec, requires_hitl = asyncio.run(_spawn())
    except (PolicyViolation, KeyError, LookupError, ValueError) as exc:
        console.print(f"[red]Spawn rejected:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    console.print(
        Panel.fit(
            f"[green]Spawned sub-agent[/green]\n"
            f"Agent ID: {spec.agent_id}\n"
            f"Mission ID: {spec.mission_id}\n"
            f"Parent ID: {spec.parent_id}\n"
            f"Name: {spec.name} ({spec.role})\n"
            f"Depth: {spec.depth} | Risk: {spec.risk_ceiling.value} | Mode: {spec.execution_mode.value}\n"
            f"L2 Members: {len(spec.subagent_profiles)} | Code Interpreter: {spec.use_code_interpreter}\n"
            f"Status: {spec.status.value} | Requires HITL: {requires_hitl}",
            title="Sub-Agent Spawned",
        )
    )


@agent_app.command("list")
def agent_list(
    mission: str | None = typer.Option(None, "--mission", help="Filter by mission ID."),
    status: str | None = typer.Option(None, "--status", help="Filter by agent status."),
    demo: bool = typer.Option(False, "--demo", help="Use demo SQLite store."),
) -> None:
    """List managed agents with lifecycle state and hierarchy depth."""
    status_enum: AgentStatus | None = None
    if status is not None and status.strip():
        try:
            status_enum = AgentStatus(status.strip())
        except ValueError as exc:
            console.print(f"[red]Invalid status `{status}`:[/red] {exc}")
            raise typer.Exit(code=1) from exc

    rt = AgentTeamRuntime(demo=demo)

    async def _load() -> list[AgentSpec]:
        await rt.initialize()
        return await rt.agent_manager.list_agents(mission_id=mission, status=status_enum)

    agents = asyncio.run(_load())
    table = Table(title=f"Managed Agents ({len(agents)})")
    table.add_column("Agent ID", style="cyan", no_wrap=True)
    table.add_column("Mission", no_wrap=True)
    table.add_column("Parent", no_wrap=True)
    table.add_column("Depth", justify="right")
    table.add_column("Name", style="bold")
    table.add_column("Role")
    table.add_column("Risk")
    table.add_column("Status")
    for a in agents:
        table.add_row(
            a.agent_id,
            a.mission_id,
            a.parent_id or "-",
            str(a.depth),
            a.name,
            a.role,
            a.risk_ceiling.value,
            a.status.value,
        )
    console.print(table)


@agent_app.command("update")
def agent_update(
    agent_id: str = typer.Argument(..., help="Agent ID to update."),
    status: str | None = typer.Option(None, "--status", help="New lifecycle status."),
    prompt: str | None = typer.Option(None, "--prompt", help="Updated system prompt."),
    timeout: int | None = typer.Option(None, "--timeout", help="Updated timeout in seconds."),
    demo: bool = typer.Option(False, "--demo", help="Use demo SQLite store."),
) -> None:
    """Update a managed sub-agent's status, prompt, or timeout."""
    status_enum: AgentStatus | None = None
    if status is not None and status.strip():
        try:
            status_enum = AgentStatus(status.strip())
        except ValueError as exc:
            console.print(f"[red]Invalid status `{status}`:[/red] {exc}")
            raise typer.Exit(code=1) from exc

    rt = AgentTeamRuntime(demo=demo)

    async def _update() -> AgentSpec:
        await rt.initialize()
        return await rt.agent_manager.update_agent(
            agent_id,
            system_prompt=prompt,
            status=status_enum,
            timeout_seconds=timeout,
        )

    try:
        updated = asyncio.run(_update())
    except (PolicyViolation, KeyError, LookupError, ValueError) as exc:
        console.print(f"[red]Update rejected:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    console.print(
        f"[green]Updated agent[/green] {updated.agent_id} "
        f"(status={updated.status.value}, timeout={updated.timeout_seconds}s)."
    )


@agent_app.command("terminate")
def agent_terminate(
    agent_id: str = typer.Argument(..., help="Agent ID to terminate."),
    reason: str = typer.Option(
        "terminated by executive", "--reason", help="Audit reason for termination."
    ),
    cascade: bool = typer.Option(
        True, "--cascade/--no-cascade", help="Cascade termination to descendant sub-agents."
    ),
    demo: bool = typer.Option(False, "--demo", help="Use demo SQLite store."),
) -> None:
    """Terminate a managed agent (and optionally all its descendants)."""
    rt = AgentTeamRuntime(demo=demo)

    async def _term() -> list[AgentSpec]:
        await rt.initialize()
        return await rt.agent_manager.terminate_agent(agent_id, reason=reason, cascade=cascade)

    try:
        terminated = asyncio.run(_term())
    except (KeyError, LookupError, ValueError) as exc:
        console.print(f"[red]Termination failed:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    ids = ", ".join(a.agent_id for a in terminated)
    console.print(f"[yellow]Terminated {len(terminated)} agent(s):[/yellow] {ids}")


@agent_app.command("assign")
def agent_assign(
    agent_id: str = typer.Argument(..., help="Target agent ID."),
    title: str = typer.Option(..., "--title", help="Assignment title."),
    instruction: str = typer.Option(..., "--instruction", help="Scoped task instruction."),
    criteria: list[str] | None = typer.Option(
        None, "--criteria", help="Acceptance criterion (repeatable)."
    ),
    dry_run: bool = typer.Option(
        True, "--dry-run/--execute", help="Simulate side effects vs execute."
    ),
    demo: bool = typer.Option(False, "--demo", help="Run in offline demo mode."),
) -> None:
    """Assign a task directly to a managed sub-agent and display its structured feedback."""
    rt = AgentTeamRuntime(demo=demo)
    try:
        result = asyncio.run(
            rt.assign_task(
                agent_id=agent_id,
                title=title,
                instruction=instruction,
                acceptance_criteria=criteria or [],
                dry_run=dry_run,
            )
        )
    except (PolicyViolation, KeyError, LookupError, ValueError) as exc:
        console.print(f"[red]Assignment failed:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    feedback = result.get("feedback", result)
    findings = feedback.get("key_findings", [])
    findings_block = "\n".join(f"  - {item}" for item in findings) if findings else "  (none)"
    console.print(
        Panel.fit(
            f"Agent ID: {feedback.get('agent_id', agent_id)}\n"
            f"Status: {feedback.get('status', 'completed')}\n"
            f"Summary: {feedback.get('summary', '')}\n"
            f"Key Findings:\n{findings_block}",
            title=f"Assignment Result: {title}",
        )
    )


if __name__ == "__main__":
    app()
