"""Blast radius: what uses a file or function, and so may break if it changes."""

import re
from dataclasses import dataclass
from pathlib import Path

import duckdb

from chronotrace.code import is_test
from chronotrace.errors import ChronoTraceError
from chronotrace.git import run_git
from chronotrace.load import connect

MAX_STEPS = 3


@dataclass(frozen=True)
class Use:
    path: str
    line: int
    inside: str | None
    target: str | None
    how: str
    text: str

    @property
    def in_test(self) -> bool:
        return is_test(self.path)


@dataclass(frozen=True)
class Impact:
    path: str
    name: str | None
    commit: str
    direct: list[Use]
    possible: list[Use]
    indirect: list[tuple[int, str]]  # (steps away, file or file:function)
    mentions: list[str]  # lines in files that are not Python
    notes: list[str]

    @property
    def label(self) -> str:
        return f"{self.path}:{self.name}" if self.name else self.path


def _resolve(con, subject: str) -> tuple[str, str | None]:
    """Turn what the user typed into a file, and a name inside it if one was given."""
    subject = subject.strip().replace("\\", "/").removeprefix("./").removesuffix("()")
    if not con.execute("SELECT count(*) FROM code_files").fetchone()[0]:
        raise ChronoTraceError("The loaded project has no Python code. Other languages come later.")

    file, _, name = subject.replace("::", ":").partition(":")
    looks_like_file = "/" in file or re.search(r"\.\w{1,5}$", file) and not name and " " not in file
    paths = con.execute(
        "SELECT path FROM code_files WHERE path = $f OR ends_with(path, '/' || $f) OR module = $f "
        "ORDER BY path <> $f, path",
        {"f": file},
    ).fetchall()
    paths = [path for (path,) in paths]
    if file in paths:
        paths = [file]
    if len(paths) > 1:
        raise ChronoTraceError(f"Several files match {file}: {', '.join(paths[:10])}")
    if paths and not name:
        return paths[0], None

    wanted, where = (name, paths) if name else (file, None)
    if name and not paths:
        raise ChronoTraceError(f"No Python file called {file} in the latest commit.")
    found = con.execute(
        "SELECT path, name FROM code_symbols WHERE (name = $n OR ends_with(name, '.' || $n)) "
        "AND ($p IS NULL OR path = $p) ORDER BY path, name",
        {"n": wanted, "p": where[0] if where else None},
    ).fetchall()
    if not where and not found and "." in wanted:
        # A full dotted name, such as shop.tax.calculate_tax.
        found = con.execute(
            "SELECT s.path, name FROM code_symbols s JOIN code_files f ON f.path = s.path "
            "WHERE module || '.' || name = ?",
            [wanted],
        ).fetchall()
    exact = [item for item in found if item[1] == wanted]
    found = exact or found
    if len(found) == 1:
        return found[0]
    if found:
        options = ", ".join(f"{path}:{name}" for path, name in found[:10])
        raise ChronoTraceError(f"{len(found)} things are called {wanted}. Pick one: {options}")
    if looks_like_file:
        raise ChronoTraceError(
            f"No Python file called {file} in the latest commit. It may be another language, "
            "deleted or moved."
        )
    raise ChronoTraceError(f"No Python file, function or class called {wanted}.")


def _users(con, path: str, name: str | None, certain: bool = True) -> list[Use]:
    """Uses of a file from other files, or uses of a name from anywhere."""
    rows = con.execute(
        """
        SELECT path, line, inside, target_name, how, text FROM code_uses
        WHERE target_path = $path AND certain = $certain
          AND CASE WHEN $name IS NULL THEN path <> $path
                   ELSE target_name = $name OR starts_with(target_name, $name || '.') END
        ORDER BY path, line, target_name
        """,
        {"path": path, "name": name, "certain": certain},
    ).fetchall()
    uses = [Use(*row) for row in rows]
    if not name:  # one line can use several things in the file
        uses = list({(use.path, use.line, use.inside): use for use in uses}.values())
    # Code inside a class that uses its own methods is not outside use of the class.
    return [
        use
        for use in uses
        if not (name and use.path == path and (use.inside or "").startswith(name + "."))
    ]


def _indirect(con, path: str, name: str | None, direct: list[Use]) -> list[tuple[int, str]]:
    seen, found = {(path, name)}, []
    level = direct
    for steps in range(2, MAX_STEPS + 1):
        users = {(use.path, use.inside if name else None) for use in level}
        users = {user for user in users if user not in seen and (user[1] or not name)}
        seen |= users
        level = [use for user in sorted(users, key=str) for use in _users(con, *user)]
        reached = {(use.path, use.inside if name else None) for use in level} - seen
        found += [(steps, f"{p}:{n}" if n else p) for p, n in sorted(reached, key=str)]
    return list({label: (steps, label) for steps, label in reversed(found)}.values())[::-1]


def _mentions(repo: str, commit: str, path: str, module: str, name: str | None) -> list[str]:
    """Lines outside Python files that name the code, such as settings and entry points."""
    terms = [f"{module}:{name}", f"{module}.{name}"] if name else [path]
    if not name and "." in module:
        terms.append(module)
    options = [part for term in terms for part in ("-e", term)]
    output = run_git(
        Path(repo), "grep", "-nIFw", *options, commit, "--", ":!*.py", allow_exit_1=True
    )
    return [line.removeprefix(f"{commit}:")[:200] for line in output.splitlines()]


def impact(db_path: Path, subject: str) -> Impact:
    with connect(db_path, read_only=True) as con:
        try:
            path, name = _resolve(con, subject)
        except duckdb.CatalogException as exc:
            raise ChronoTraceError("Run `uv run chronotrace load` to read the code first.") from exc
        repo, commit = con.execute("SELECT repo, commit FROM project").fetchone()
        module, runs, parsed = con.execute(
            "SELECT module, runs_directly, parsed FROM code_files WHERE path = ?", [path]
        ).fetchone()
        unparsed = con.execute("SELECT count(*) FROM code_files WHERE NOT parsed").fetchone()[0]
        direct = _users(con, path, name)
        possible = _users(con, path, name, certain=False)
        kind, decorated = None, False
        if name:
            kind, decorated = con.execute(
                "SELECT kind, decorated FROM code_symbols WHERE path = ? AND name = ?",
                [path, name],
            ).fetchone()
        if kind == "method":
            rows = con.execute(
                "SELECT path, line, inside, target_name, how, text FROM code_uses "
                "WHERE target_path IS NULL AND target_name = ? ORDER BY path, line",
                [name.rpartition(".")[2]],
            ).fetchall()
            possible += [Use(*row) for row in rows]
        indirect = _indirect(con, path, name, direct)

    notes = []
    if not parsed:
        notes.append("This file could not be parsed, so what it uses is unknown.")
    if unparsed:
        notes.append(f"{unparsed} Python files could not be parsed; uses in them are missing.")
    if decorated:
        notes.append("It has a decorator, so a framework may call it without a visible caller.")
    if runs and not name:
        notes.append("This file can be run directly, by a person or a scheduled job.")
    return Impact(
        path=path,
        name=name,
        commit=commit,
        direct=direct,
        possible=possible,
        indirect=indirect,
        mentions=_mentions(repo, commit, path, module, name),
        notes=notes,
    )
