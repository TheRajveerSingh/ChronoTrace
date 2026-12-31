"""Command line interface."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Annotated

import typer
from rich.console import Console
from rich.markup import escape

from chronotrace.checks import run_checks
from chronotrace.config import load_settings
from chronotrace.errors import ChronoTraceError
from chronotrace.graph import build_graph, open_graph
from chronotrace.load import find as find_items
from chronotrace.load import load as load_sources
from chronotrace.load import matching_lines
from chronotrace.sample import SAMPLE_DIR, SAMPLE_REPO, build_sample_repo
from chronotrace.why import Event
from chronotrace.why import why as tell_why

app = typer.Typer(
    help="Trace code back to the tickets, discussions and decisions behind it.",
    no_args_is_help=True,
    add_completion=False,
)
console = Console(emoji=False, highlight=False)


@contextmanager
def _working(message: str) -> Iterator[None]:
    """Show a spinner, and turn known errors into a short message."""
    try:
        with console.status(message):
            yield
    except ChronoTraceError as exc:
        console.print(f"[red]FAIL[/] {escape(str(exc))}", soft_wrap=True)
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


@app.command()
def load() -> None:
    """Load the sample shop into DuckDB and build the graph."""
    settings = load_settings()
    with _working("Loading sources..."):
        report = load_sources(settings.duckdb_path, SAMPLE_DIR, SAMPLE_REPO)
    for source, count in report.counts.items():
        console.print(f"[green]OK  [/] {source:<8} {count:>4}")
    console.print(
        f"\n{report.noise} Slack messages marked as noise (kept, but hidden from search)."
        f"\n{report.duplicates} duplicate Slack messages skipped."
    )
    for source, target in report.missing:
        name = target.split(":", 1)[1]
        console.print(
            f"[yellow]Note[/] {name} is mentioned in {escape(source)} but does not exist.",
            soft_wrap=True,
        )
    with _working("Building the graph..."), open_graph(settings) as driver:
        nodes, links = build_graph(driver, settings.duckdb_path)
    console.print(f"\n[green]OK  [/] graph    {nodes} nodes, {links} links")
    console.print("\nTry:  uv run chronotrace why shop/tax.py")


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


def _print_event(event: Event, show_text: bool = True) -> None:
    details = " | ".join(d for d in (event.author, event.status) if d)
    details = f"  [dim]{escape(details)}[/]" if details else ""
    guess = "  [yellow]possible link[/]" if event.confidence < 0.9 else ""
    console.print(
        f"[cyan]{event.happened_at:%Y-%m-%d}[/]  {event.source:<8} [bold]{escape(event.title)}[/]"
        f"{details}{guess}",
        soft_wrap=True,
    )
    for line in (event.text or "").splitlines() if show_text else ():
        if line.strip():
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
    for event in story.events:
        _print_event(event)
    if not story.has_reason:
        console.print("\n[yellow]No ticket, decision or discussion explains these commits.[/]")
    if story.still_open:
        console.print("\n[bold]Still open in the same feature[/]")
        shown = {event.id for event in story.events}
        for event in story.still_open:
            _print_event(event, show_text=event.id not in shown)
