"""VentureGraph CLI (`vg`): init, demo, scan, plan, approve, revenue, packs, and serve."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path

import typer
import uvicorn
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table

from venturegraph.core.config import RuntimeSettings, save_portfolio_config
from venturegraph.core.schemas import (
    AdaptersConfig,
    ApprovalAction,
    ApprovalDecision,
    GitHubConfig,
    PortfolioConfig,
    RepoRef,
    RevenueEntry,
    RevenueGoal,
    TrackConfig,
)
from venturegraph.graph.runtime import VentureRuntime
from venturegraph.packs.registry import PackRegistry
from venturegraph.scanners.github_scanner import PortfolioScanner

app = typer.Typer(
    name="vg",
    help="VentureGraph: LangGraph Multi-Agent Chief-of-Staff for Solo Founders & Side-Hustle Portfolios.",
    no_args_is_help=True,
)
revenue_app = typer.Typer(help="Log and inspect side-hustle revenue entries.")
app.add_typer(revenue_app, name="revenue")

console = Console()


def _classify_repo_to_track(name: str, description: str) -> str:
    """Heuristic classifier used only during local `vg init --from-github` bootstrap."""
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
    table = Table(title="Installed VentureGraph Track Packs")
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
            title="VentureGraph Init Complete",
        )
    )


@app.command()
def scan(
    portfolio: str | None = typer.Option(None, "--portfolio", help="Path to portfolio YAML."),
    demo: bool = typer.Option(False, "--demo", help="Run offline demo scan with zero API keys."),
) -> None:
    """Scan all repositories in the portfolio and display engineering & monetization telemetry."""
    rt = VentureRuntime(portfolio_path=portfolio, demo=demo)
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
    """Run the VentureGraph LangGraph CEO Team: Scan -> Diagnose -> Parallel Track Packs -> HITL Approval -> Dispatch."""
    rt = VentureRuntime(portfolio_path=portfolio, demo=demo)
    console.print(
        Panel.fit(
            f"Portfolio: `{rt.resolved_portfolio_path}`\n"
            f"LLM Mode: `{'demo (offline)' if rt.router.is_demo else 'live'}` | "
            f"North Star: `{rt.portfolio.north_star.current_monthly_revenue:,.0f} -> "
            f"{rt.portfolio.north_star.target_monthly_revenue:,.0f} {rt.portfolio.north_star.currency}/mo`",
            title="VentureGraph CEO Multi-Agent Run",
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
                    f"[yellow]Thread `{tid}` remains durably checkpointed. Approve later via `vg approve {tid}` or the Web UI.[/yellow]"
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
    rt = VentureRuntime(portfolio_path=portfolio, demo=demo)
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
    """Run a zero-key, offline end-to-end VentureGraph demonstration."""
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
    rt = VentureRuntime(portfolio_path=portfolio, demo=demo)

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
    rt = VentureRuntime(portfolio_path=portfolio, demo=demo)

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
        help="VentureGraph repository root directory (ensures .local/ resolves cleanly from any CWD).",
    ),
    portfolio: str | None = typer.Option(None, "--portfolio", help="Path to portfolio YAML."),
    demo: bool = typer.Option(False, "--demo", help="Expose offline demo portfolio over MCP."),
) -> None:
    """Run the VentureGraph stdio MCP server for zero-API-key Antigravity / Claude Code / Codex integration."""
    from venturegraph.mcp_server.server import run_stdio_server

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
    """Launch the FastAPI backend + VentureGraph Web Command Center."""
    from venturegraph.server.app import create_app

    fastapi_app = create_app(portfolio_path=portfolio, demo=demo)
    console.print(
        Panel.fit(
            f"VentureGraph CEO Command Center starting at [bold cyan]http://{host}:{port}[/bold cyan]\n"
            f"API Docs: `http://{host}:{port}/docs` | Mode: `{'demo' if demo else 'local/live'}`",
            title="VentureGraph Server",
        )
    )
    uvicorn.run(fastapi_app, host=host, port=port, log_level="info")


def _render_completed_output(result: dict) -> None:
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


if __name__ == "__main__":
    app()
