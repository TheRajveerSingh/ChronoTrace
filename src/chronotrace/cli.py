"""Command line interface."""

import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Annotated

import duckdb
import typer
from rich.console import Console
from rich.markup import escape

from chronotrace.checks import run_checks
from chronotrace.config import Settings, load_settings
from chronotrace.errors import ChronoTraceError
from chronotrace.graph import build_graph, open_graph
from chronotrace.impact import impact as find_impact
from chronotrace.load import LoadReport, matching_lines
from chronotrace.load import find as find_items
from chronotrace.load import load as load_sources
from chronotrace.project import load_project
from chronotrace.sample import (
    DEMO_DIR,
    DEMO_REPO,
    SAMPLE_DIR,
    SAMPLE_REPO,
    build_demo_repo,
    build_sample_repo,
)
from chronotrace.slack import Slack
from chronotrace.web import serve
from chronotrace.why import Event, most_relevant
from chronotrace.why import why as tell_why

app = typer.Typer(
    help="Trace code back to the tickets, discussions and decisions behind it.",
    no_args_is_help=True,
    add_completion=False,
)
console = Console(emoji=False, highlight=False)


@app.callback()
def main() -> None:
    # When saved to a file on Windows, output may not allow emoji. Show "?" instead of failing.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")


@contextmanager
def _working(message: str) -> Iterator[None]:
    """Show a spinner, and turn known errors into a short message."""
    try:
        with console.status(message):
            yield
    except ChronoTraceError as exc:
        console.print(f"[red]FAIL[/] {escape(str(exc))}", soft_wrap=True)
        raise typer.Exit(1) from exc
    except duckdb.ProgrammingError as exc:  # empty, or from an older version
        console.print("[red]FAIL[/] Nothing is loaded yet. Run `uv run chronotrace load`.")
        raise typer.Exit(1) from exc


@app.command()
def doctor() -> None:
    """Check that ChronoTrace can reach its databases."""
    with _working("Checking connections..."):
        results = run_checks(load_settings())
    for result in results:
        label = "[green]OK  [/]" if result.ok else "[red]FAIL[/]"
        console.print(f"{label} [bold]{result.name}[/]  {escape(result.detail)}", soft_wrap=True)
        if result.fix:
            console.print(f"     Fix: {escape(result.fix)}", soft_wrap=True)
    if not all(result.ok for result in results):
        raise typer.Exit(1)
    console.print("\nEverything is ready.")


@app.command()
def sample() -> None:
    """Build the sample shop's Git repository."""
    with _working("Building the sample repository..."):
        hashes = build_sample_repo()
    path = escape(str(SAMPLE_REPO))
    console.print(f"[green]OK  [/] {len(hashes)} commits in {path}", soft_wrap=True)
    console.print("\nNext:  uv run chronotrace load")


def _finish_load(settings: Settings, report: LoadReport, example: str, complete: bool) -> None:
    """Show what was loaded, then build the graph. Complete: the project's whole history is here."""
    for source, count in report.counts.items():
        console.print(f"[green]OK  [/] {source:<8} {count:>6}")
    if report.python_files:
        console.print(f"[green]OK  [/] code     {report.python_files:>6} Python files")
    if "slack" in report.counts:
        console.print(
            f"\n{report.noise} Slack messages marked as noise (kept, but hidden from search)."
            f"\n{report.duplicates} duplicate Slack messages skipped."
        )
    if report.changed_meetings:
        console.print(
            f"[yellow]Note[/] Meetings edited since they were read: {report.changed_meetings}. "
            "Have them read again.",
            soft_wrap=True,
        )
    if report.missing:
        names = sorted({target.split(":", 1)[1] for _, target in report.missing})
        reason = "do not exist" if complete else "are deleted, or outside what was loaded"
        console.print(
            f"[yellow]Note[/] {len(names)} mentioned tickets or ADRs {reason}: "
            f"{', '.join(names[:5])}{', ...' if len(names) > 5 else ''}",
            soft_wrap=True,
        )
    with _working("Building the graph..."), open_graph(settings) as driver:
        nodes, links = build_graph(driver, settings.duckdb_path)
    console.print(f"[green]OK  [/] graph    {nodes} nodes, {links} links")
    console.print(f"\nTry:  uv run chronotrace why {example}")


@app.command()
def load(
    repo: Annotated[
        str | None, typer.Option(help="A Git folder or https:// address. Default: the sample.")
    ] = None,
    since: Annotated[
        datetime | None, typer.Option(formats=["%Y-%m-%d"], help="Load history from this day.")
    ] = None,
    jira: Annotated[str | None, typer.Option(help="Address of a public Jira site.")] = None,
    project: Annotated[str | None, typer.Option(help="Jira project key, such as KAFKA.")] = None,
    slack: Annotated[
        bool, typer.Option("--slack", help="Add messages from the Slack workspace set in .env.")
    ] = False,
    meetings: Annotated[
        Path | None,
        typer.Option(help="Add a folder of meeting transcripts.", exists=True, file_okay=False),
    ] = None,
) -> None:
    """Load a project into DuckDB and build the graph. Replaces what was loaded before."""
    settings = load_settings()
    if repo is None:
        if since or jira or project:
            raise typer.BadParameter("--since, --jira and --project need --repo.")
    elif since is None:
        raise typer.BadParameter("--repo needs --since, such as --since 2026-01-01.")
    messages = None
    if slack:
        with _working("Connecting to Slack..."), Slack(settings.slack_token) as workspace:
            messages = workspace.fetch(since, progress=console.print)
        if messages.not_joined:
            console.print(
                f"[yellow]Note[/] Public channels the Slack app is not in: {messages.not_joined}. "
                "They are not loaded.",
                soft_wrap=True,
            )
    if repo is None:
        with _working("Loading sources..."):
            report = load_sources(
                settings.duckdb_path, SAMPLE_DIR, SAMPLE_REPO, slack=messages, meetings=meetings
            )
    else:
        with _working("Starting..."):
            report = load_project(
                settings.duckdb_path,
                repo,
                since,
                jira,
                project,
                messages,
                meetings,
                console.print,
            )
    example = "shop/tax.py" if repo is None else "<file, ticket or commit>"
    _finish_load(settings, report, example, complete=repo is None)


@app.command()
def demo() -> None:
    """Load the demo project, RideLine. Replaces what was loaded before."""
    settings = load_settings()
    with _working("Building RideLine's history..."):
        build_demo_repo()
    with _working("Loading sources..."):
        report = load_sources(settings.duckdb_path, DEMO_DIR / "records", DEMO_REPO)
    _finish_load(settings, report, "rideline/cancellation.py", complete=True)


@app.command()
def find(
    text: Annotated[str, typer.Argument(help="A word or phrase; capitals don't matter.")],
    since: Annotated[
        datetime | None, typer.Option(formats=["%Y-%m-%d"], help="First day to include.")
    ] = None,
    until: Annotated[
        datetime | None, typer.Option(formats=["%Y-%m-%d"], help="Last day to include.")
    ] = None,
) -> None:
    """Search every source for some text, oldest first."""
    with _working("Searching..."):
        rows = find_items(load_settings().duckdb_path, text, since, until)
    if not rows:
        console.print(f'Nothing found for "{escape(text)}". Try a shorter word or wider dates.')
        return
    for happened_at, source, title, author, content, item_id in rows:
        byline = f"  [dim]{escape(author)}[/]" if author else ""
        console.print(
            f"[cyan]{happened_at:%Y-%m-%d}[/]  {source:<8} [bold]{escape(title)}[/]{byline}",
            soft_wrap=True,
        )
        for line in matching_lines(content, title, text):
            console.print(f"            {escape(line)}", soft_wrap=True)
        console.print(f"            [dim]{escape(item_id)}[/]", soft_wrap=True)
    console.print(f"\n{len(rows)} found.")


def _clip(text: str | None) -> list[str]:
    lines = [line for line in (text or "").splitlines() if line.strip()]
    return lines if len(lines) <= 6 else [*lines[:6], "..."]


def _print_event(event: Event, show_text: bool = True) -> None:
    details = " | ".join(d for d in (event.author, event.status) if d)
    details = f"  [dim]{escape(details)}[/]" if details else ""
    guess = "  [yellow]possible link[/]" if event.confidence < 0.9 else ""
    console.print(
        f"[cyan]{event.happened_at:%Y-%m-%d}[/]  {event.source:<8} [bold]{escape(event.title)}[/]"
        f"{details}{guess}",
        soft_wrap=True,
    )
    for line in _clip(event.text) if show_text else ():
        console.print(f"            {escape(line)}", soft_wrap=True)


@app.command()
def why(
    subject: Annotated[str, typer.Argument(help="A file, ticket, ADR, commit or feature.")],
) -> None:
    """Show the history and decisions behind something, oldest first."""
    settings = load_settings()
    with _working("Following links..."), open_graph(settings) as driver:
        story = tell_why(driver, settings.duckdb_path, subject)
    console.print(f"[bold]{escape(story.name)}[/]\n")
    shown_events = most_relevant(story.events, 40)
    for event in shown_events:
        _print_event(event)
    if len(shown_events) < len(story.events):
        console.print(f"\n{len(story.events) - len(shown_events)} less relevant events not shown.")
    if story.loaded_since:
        console.print(f"\nOnly history since {story.loaded_since:%Y-%m-%d} is loaded.")
    if not story.has_reason:
        console.print("\n[yellow]No ticket, decision or discussion explains these commits.[/]")
    if story.still_open:
        console.print("\n[bold]Still open in the same feature[/]")
        shown = {event.id for event in shown_events}
        for event in story.still_open:
            _print_event(event, show_text=event.id not in shown)


@app.command()
def ui(
    subject: Annotated[
        str | None, typer.Argument(help="Open at this file, ticket, ADR, commit or feature.")
    ] = None,
    port: Annotated[int, typer.Option(help="Port on this computer.")] = 8765,
    browser: Annotated[bool, typer.Option(help="Open the page in your browser.")] = True,
) -> None:
    """Open the timeline page. Only this computer can reach it."""

    def ready(url: str) -> None:
        console.print(f"[green]OK  [/] Timeline at {url}", soft_wrap=True)
        console.print("     Press Ctrl+C to stop.")
        if browser:
            typer.launch(url)

    try:
        serve(load_settings(), port, subject, ready)
    except ChronoTraceError as exc:
        console.print(f"[red]FAIL[/] {escape(str(exc))}", soft_wrap=True)
        raise typer.Exit(1) from exc


@app.command()
def impact(
    subject: Annotated[
        str, typer.Argument(help="A Python file, function or class, such as shop/tax.py:TAX_RATE.")
    ],
) -> None:
    """Show what uses a Python file or function, before you change or delete it."""
    with _working("Checking uses..."):
        result = find_impact(load_settings().duckdb_path, subject)
    console.print(f"[bold]{escape(result.label)}[/]  [dim]at commit {result.commit[:10]}[/]")
    for title, uses in (("Used by", result.direct), ("Possibly used by", result.possible)):
        if uses:
            console.print(f"\n[bold]{title}[/]")
        for use in uses[:40]:
            where = f" in {use.inside}" if use.inside else ""
            tag = "  [dim]test[/]" if use.in_test else ""
            console.print(f"[cyan]{escape(use.path)}:{use.line}[/]{escape(where)}{tag}")
            console.print(f"    {escape(use.text)}", soft_wrap=True)
        if len(uses) > 40:
            console.print(f"and {len(uses) - 40} more.")
    if result.indirect:
        console.print("\n[bold]Reached through those[/]")
        for steps, label in result.indirect[:40]:
            console.print(f"{escape(label)}  [dim]{steps} steps[/]")
    if result.mentions:
        console.print("\n[bold]Named in other files[/]")
        for line in result.mentions[:20]:
            console.print(escape(line), soft_wrap=True)
    if not (result.direct or result.possible or result.mentions):
        console.print("\nNo uses found.")
    console.print()
    for note in result.notes:
        console.print(f"[yellow]Note[/] {escape(note)}")
    console.print(
        "[yellow]Note[/] Uses from other repositories, or by names built while the program runs, "
        "cannot be seen."
    )
